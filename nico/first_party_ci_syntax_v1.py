"""Bounded Python syntax measurement for verified first-party CI inputs.

This is not test execution, production complexity analysis, or release proof.
"""
from __future__ import annotations

import ast
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import time

_MAX_FILES = 2_500
_MAX_FILE_BYTES = 256 * 1024
_MAX_BYTES = 24 * 1024 * 1024
_DEADLINE_SECONDS = 12


def measure_first_party_ci_syntax(checkout: Path, *, repository: str, verified_commit: str,
                                  verified_tree: str, env: dict[str, str]) -> dict:
    """Read exact local Git blobs, retain only aggregate measurements."""
    from nico.first_party_ci_cohort_v1 import collect_first_party_ci_cohort
    from nico.snapshot_repository_evidence import _bounded_git_bytes

    measurement = None
    deadline = time.monotonic() + _DEADLINE_SECONDS

    def observe(members: tuple[tuple[bytes, bytes, bytes, int], ...]) -> None:
        nonlocal measurement
        selected: list[tuple[bytes, int]] = []
        total = 0
        size_excluded = budget_excluded = 0
        for _path, _mode, oid, size in members:
            if size > _MAX_FILE_BYTES:
                size_excluded += 1
            elif len(selected) == _MAX_FILES or total + size > _MAX_BYTES:
                budget_excluded += 1
            else:
                selected.append((oid, size))
                total += size
        parsed = invalid = unavailable = examined_bytes = 0
        acquisition_failed = False
        digest = hashlib.sha256()
        if selected:
            try:
                raw = _bounded_git_bytes(
                    checkout, env, ("cat-file", "--batch"), limit=total + len(selected) * 128,
                    deadline=deadline, data=b"\n".join(oid for oid, _size in selected) + b"\n",
                )
                stream = io.BytesIO(raw)
            except (OSError, ValueError, subprocess.SubprocessError):
                acquisition_failed = True
                stream = io.BytesIO()
            for oid, size in selected:
                if time.monotonic() >= deadline or acquisition_failed:
                    break
                found_header = stream.readline()
                if found_header == oid + b" missing\n":
                    unavailable += 1
                    continue
                if found_header != oid + b" blob " + str(size).encode("ascii") + b"\n":
                    break
                content = stream.read(size)
                if len(content) != size or stream.read(1) != b"\n":
                    break
                header = b"blob " + str(size).encode("ascii") + b"\0"
                if hashlib.sha1(header + content, usedforsecurity=False).hexdigest().encode("ascii") != oid:
                    unavailable += 1
                    continue
                if content.startswith(b"version https://git-lfs.github.com/spec/v1"):
                    unavailable += 1
                    continue
                try:
                    ast.parse(content)
                except (SyntaxError, UnicodeError, ValueError, RecursionError):
                    result = b"syntax_unavailable"
                else:
                    result = b"parsed"
                # The parser is cooperative rather than preemptive: do not
                # credit a result that returned after the overall deadline.
                if time.monotonic() >= deadline:
                    break
                if result == b"parsed":
                    parsed += 1
                else:
                    invalid += 1
                examined_bytes += size
                digest.update(oid + b"\0" + result + b"\n")
        examined = parsed + invalid
        measurement = {
            "artifact_schema": "nico.first-party-ci-python-syntax.v1",
            "method": "python_ast_parse",
            "parser_version": ".".join(map(str, sys.version_info[:3])),
            "eligible_files": len(members),
            "verified_bytes_examined": examined_bytes,
            "syntax_examined_files": examined,
            "syntax_parsed_files": parsed,
            "syntax_not_parsed_files": invalid,
            "size_limit_skips": size_excluded,
            "budget_skips": budget_excluded,
            "unavailable_or_not_reached_files": len(selected) - examined,
            "blob_identity_or_lfs_unavailable_files": unavailable,
            "observed_outcomes_sha256": digest.hexdigest() if examined else None,
            "complete": bool(members) and examined == len(members),
            "limits": {"file_count": _MAX_FILES, "per_file_bytes": _MAX_FILE_BYTES,
                       "total_bytes": _MAX_BYTES, "deadline_seconds": _DEADLINE_SECONDS,
                       "deadline_mode": "cooperative_no_late_credit"},
            "tests_executed": False,
            "counts_toward_production_complexity": False,
        }

    inventory = collect_first_party_ci_cohort(
        checkout, repository=repository, verified_commit=verified_commit,
        verified_tree=verified_tree, env=env, _observe_membership=observe,
    )
    if measurement is not None:
        # Bind outcomes and the complete disposition counts to the verified
        # inventory (whose digest includes exact repo, commit, tree and selector).
        binding = {"eligible_inventory_sha256": inventory["eligible_inventory_sha256"],
                   "measurement": measurement}
        encoded = json.dumps(binding, sort_keys=True, separators=(",", ":"), allow_nan=False)
        measurement["measurement_sha256"] = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return {**inventory, "analysis_observed": bool(measurement and measurement["syntax_examined_files"]),
            "python_syntax_measurement": measurement}
