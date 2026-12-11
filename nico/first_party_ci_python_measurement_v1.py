"""Measure the first-party CI cohort with the existing Python AST engine."""
from __future__ import annotations

from collections import Counter
from hashlib import sha1, sha256
import re
import subprocess
import time

_VERSION = "nico.first-party-ci-python-measurement.v1"
_METHOD_VERSION = "nico.full_assessment_complexity_evidence._analyze_python:v1"
_OID = re.compile(rb"[0-9a-f]{40}")
_PER_FILE = 256 * 1024
_TOTAL = 12 * 1024 * 1024
_SECONDS = 8


def measure_first_party_ci_python(cohort, membership, *, read_blob, _observe_analyzed=None, clock=time.monotonic):
    """read_blob receives (oid: bytes, size: int, deadline: float), never a path.

    Pass scoped inputs from the trusted local collector only. The observer
    receives an immutable ordered tuple of successful (path, oid) pairs.
    """
    missing = {"artifact_schema": _VERSION, "status": "insufficient_evidence",
               "method": "python_ast", "method_version": _METHOD_VERSION}
    if cohort.get("status") != "eligible_population_verified":
        return {**missing, "reason": "eligible_inventory_unavailable"}
    binding = {key: cohort[key] for key in
               ("repository", "commit_sha", "tree_sha", "selector_blob_oid", "eligible_inventory_sha256")}
    eligible = cohort.get("eligible_files")
    if type(eligible) is not int or eligible < 0 or type(membership) is not tuple or len(membership) != eligible:
        return {**missing, **binding, "reason": "eligible_inventory_mismatch"}
    digest = sha256()
    for field in ("repository", "commit_sha", "tree_sha", "selector_blob_oid"):
        digest.update(binding[field].encode("ascii") + b"\0")
    prev = b""
    for path, mode, oid, size in membership:
        if (type(path) is not bytes or path <= prev or not path.startswith(b"tests/")
                or not path.rsplit(b"/", 1)[-1].startswith(b"test_") or not path.endswith(b".py")
                or mode not in (b"100644", b"100755") or type(oid) is not bytes or not _OID.fullmatch(oid)
                or type(size) is not int or size < 0):
            return {**missing, **binding, "reason": "eligible_inventory_mismatch"}
        prev = path
        digest.update(mode + b" " + oid + b" " + str(size).encode("ascii") + b"\t" + path + b"\0")
    if digest.hexdigest() != binding["eligible_inventory_sha256"]:
        return {**missing, **binding, "reason": "eligible_inventory_mismatch"}
    if eligible == 0:
        return {**missing, **binding, "eligible_files": 0, "reason": "no_eligible_python_files"}

    from nico.full_assessment_complexity_evidence import _analyze_python
    deadline = clock() + _SECONDS
    analyzed = []
    measures = Counter()
    grades = Counter()
    misses = Counter()
    charged = 0
    measured_digest = sha256(digest.digest())
    membership_digest = sha256(digest.digest())
    for index, (path, _mode, oid, size) in enumerate(membership):
        if clock() >= deadline:
            misses["deadline_unexamined"] += eligible - index
            break
        if size > _PER_FILE:
            misses["file_limit"] += 1
            continue
        if charged + size > _TOTAL:
            misses["input_limit"] += 1
            continue
        charged += size
        try:
            source = read_blob(oid, size, deadline)
        except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
            misses["read_unavailable"] += 1
            continue
        if (type(source) is not bytes or len(source) != size
                or sha1(b"blob " + str(size).encode("ascii") + b"\0" + source,
                        usedforsecurity=False).hexdigest().encode("ascii") != oid):
            misses["blob_integrity"] += 1
            continue
        if clock() >= deadline:
            misses["deadline_unexamined"] += eligible - index
            break
        try:
            result = _analyze_python(path.decode("utf-8"), source.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            misses["parse_unavailable"] += 1
            continue
        if result.get("status") != "analyzed" or result.get("method") != "python_ast":
            misses["parse_unavailable"] += 1
            continue
        if clock() >= deadline:
            misses["deadline_unexamined"] += eligible - index
            break
        functions = result["functions"]
        measures["source_loc"] += result["source_loc"]
        measures["function_count"] += len(functions)
        measures["class_count"] += result["classes"]
        measures["file_fan_out_sum"] += result["fan_out"]
        measures["file_internal_fan_out_sum"] += result["internal_fan_out"]
        membership_digest.update(path + b"\0" + oid + b"\0")
        measured_digest.update(path + b"\0" + oid + b"\0")
        measured_digest.update(f'{result["source_loc"]}:{result["classes"]}:{result["fan_out"]}:'
                               f'{result["internal_fan_out"]}:{len(functions)}\0'.encode("ascii"))
        for item in functions:
            cc, loc, nesting = (item[key] for key in ("cyclomatic_complexity", "loc", "max_nesting"))
            grades[item["grade"]] += 1
            measures["cyclomatic_complexity_sum"] += cc
            measures["function_loc_sum"] += loc
            measures["nesting_sum"] += nesting
            measures["max_function_cyclomatic_complexity"] = max(
                measures["max_function_cyclomatic_complexity"], cc)
            measures["max_function_nesting"] = max(measures["max_function_nesting"], nesting)
            measured_digest.update(f'{cc}:{loc}:{nesting}:{item["grade"]}\0'.encode("ascii"))
        analyzed.append((path, oid))
    if _observe_analyzed is not None:
        _observe_analyzed(tuple(analyzed))
    status = ("complete" if len(analyzed) == eligible else
              "partial" if analyzed else "insufficient_evidence")
    return {**missing, **binding, "status": status, "eligible_files": eligible,
            "analyzed_files": len(analyzed), "analyzed_membership_sha256": membership_digest.hexdigest(),
            "measurement_sha256": measured_digest.hexdigest(), "function_grade_histogram": dict(grades),
            "unmeasured_reasons": dict(misses), "structural_metrics": dict(measures),
            "input_bytes_charged": charged}

def collect_first_party_ci_complexity(checkout, *, repository, verified_commit, verified_tree, env):
    """Read the owned test cohort from the already acquired Git object store."""
    import io
    from nico.first_party_ci_cohort_v1 import collect_first_party_ci_cohort
    from nico.snapshot_repository_evidence import _bounded_git_bytes

    population = ()
    analyzed = ()

    def visit_population(rows):
        nonlocal population
        population = rows

    def visit_analyzed(rows):
        nonlocal analyzed
        analyzed = rows

    cohort = collect_first_party_ci_cohort(
        checkout, repository=repository, verified_commit=verified_commit, verified_tree=verified_tree,
        env=env, _observe_membership=visit_population,
    )
    selected = []
    charged = 0
    for _path, _mode, oid, size in population:
        if size <= _PER_FILE and charged + size <= _TOTAL:
            selected.append((oid, size))
            charged += size
    # Reuse bounded object-store reads, preserving verified work from prior
    # blocks if a later child times out. Never reset the caller's deadline.
    _batch_members = 128
    next_expected = iter(selected)
    position = 0
    stream = None
    failure = False

    def read_blob(oid, size, deadline):
        nonlocal stream, failure, position
        if next(next_expected, None) != (oid, size):
            raise ValueError("ci_complexity_blob_sequence_unverified")
        first = position
        position += 1
        if first % _batch_members == 0:
            chunk = selected[first:first + _batch_members]
            failure = False
            stream = None
            try:
                raw = _bounded_git_bytes(
                    checkout, env, ("cat-file", "--batch"),
                    limit=sum(size for _oid, size in chunk) + len(chunk) * 128,
                    deadline=deadline, data=b"\n".join(value for value, _size in chunk) + b"\n",
                )
                stream = io.BytesIO(raw)
            except (OSError, ValueError, subprocess.SubprocessError):
                failure = True
                raise
        if failure or stream is None:
            raise ValueError("ci_complexity_blob_chunk_unavailable")
        header = stream.readline()
        if header == oid + b" missing\n":
            raise ValueError("ci_complexity_blob_unavailable")
        if header != oid + b" blob " + str(size).encode("ascii") + b"\n":
            failure = True
            raise ValueError("ci_complexity_blob_frame_invalid")
        body = stream.read(size)
        if len(body) != size or stream.read(1) != b"\n":
            failure = True
            raise ValueError("ci_complexity_blob_frame_invalid")
        return body

    evidence = measure_first_party_ci_python(
        cohort, population, read_blob=read_blob, _observe_analyzed=visit_analyzed,
    )
    return evidence, analyzed
