"""Bounded exact Python measurements for NICO's private report producer.

This is an in-process helper, not an authentication or evidence storage API.
Only an authoritative snapshot loader may supply its complete exact-tree
inventory, independently bound to the authorized run, and pre-acquired bytes.
It does not read the tree, fetch blobs, run tests, execute Python, or grade
production. A checksum computed here is not independently authenticated.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import re
import time

from nico.full_assessment_complexity_evidence import (
    SOURCE_SUFFIXES, _analyze_python, _is_source_path,
)

NICO = "bonemantgrm/nico"
SELECTOR_OID = "84ebf237add5880227c403dc921ea1ba20486bcc"
METHOD = "nico.full_assessment_complexity_evidence._analyze_python:v1"
SUPPORT_PYTHON = frozenset({
    "nico/assessment_cpp_test_schedule.py",
    "nico/hosted_smoke_test.py",
    "nico/hosted_smoke_test_api.py",
    "tests/conftest.py",
    "tests/export_phase_diagnostics_probe.py",
    "tests/offline_declared_policy_fixture.py",
    "tests/offline_seven_controls_fixture.py",
    "tests/owned_worker_environment.py",
    "tests/requester_postgres_issuance.py",
    "tests/seven_row_review_pdf_probe.py",
    "tests/source_function_witness_fixture.py",
    "tests/spanish_worker_qualification_probe.py",
})
QT_REFERENCE = "tests/fixtures/bitcoin_qt_translation/bitcoin_sq.ts"
_OID = re.compile(r"[0-9a-f]{40}")
_MAX_ENTRIES = 20_000
_CI_MAX = 2500
_LIMITS = {
    "support_python": (48 * 1024, 128 * 1024, 2.0),
    "ci_python": (256 * 1024, 12 * 1024 * 1024, 8.0),
}


@dataclass(frozen=True, slots=True)
class RunBinding:
    repository: str
    run_id: str
    commit_sha: str
    snapshot_tree_sha: str
    evidence_ledger_id: str
    customer_id: str
    project_id: str


# Candidate-only addition: assessed identity, not the executor revision.
# Retain the existing selector for all other reviewed/legacy identities.
def reviewed_selector_oid(binding: RunBinding) -> str:
    if (type(binding) is RunBinding and binding.repository.casefold() == NICO
            and binding.commit_sha == "523210646664c0c0a7cc82d3e0bb62a2e721a5df"
            and binding.snapshot_tree_sha == "52fe087346163927c25762459ece0e4c0fd83c86"):
        return "8a305a3d6cfed0c88174e649eb0c600e743dfe8f"
    return SELECTOR_OID


@dataclass(frozen=True, slots=True)
class TreeMember:
    path: str
    mode: str
    oid: str
    size: int


@dataclass(frozen=True, slots=True)
class CapturedBlob:
    path: str
    oid: str
    data: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class AuthorizedPythonInput:
    """Created by the authorized loader after tree AND acquisition binding."""

    binding: RunBinding
    observed_supported_tree: tuple[TreeMember, ...]
    selector: TreeMember
    captured: tuple[CapturedBlob, ...]


@dataclass(frozen=True, slots=True)
class AcceptedMeasurement:
    path_sha256: str
    blob_oid: str
    role: str
    measurement_sha256: str


@dataclass(frozen=True, slots=True)
class PythonMeasurementBatch:
    binding: RunBinding
    observed_tree_members_sha256: str
    selector_oid: str
    method: str
    # A complete status covers the two regular Python cohorts, not the full tree.
    accepted: tuple[AcceptedMeasurement, ...]
    eligible: tuple[tuple[str, int], ...]
    missed: tuple[tuple[str, str, int], ...]
    status: str
    batch_sha256: str


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("ascii")).hexdigest()


def _oid(value):
    return type(value) is str and _OID.fullmatch(value) and value != "0" * 40


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 256
            and all(ord(ch) >= 32 and ord(ch) != 127 for ch in value)
            and bool(value.strip()))


def _path(value):
    return (type(value) is str and 0 < len(value) <= 1000 and "\\" not in value
            and all(ord(ch) >= 32 and ord(ch) != 127 and not 0xD800 <= ord(ch) <= 0xDFFF for ch in value)
            and all(part not in {"", ".", "..", ".git"} for part in value.split("/")))


def _role(path):
    if path == QT_REFERENCE:
        return None
    ci_member = (path.startswith("tests/") and path.rsplit("/", 1)[-1].startswith("test_")
                 and path.endswith(".py"))
    support_member = path in SUPPORT_PYTHON
    if (ci_member or support_member) and (_is_source_path(path) or ci_member and support_member):
        raise ValueError("duplicate_complexity_cohort")
    return "ci_python" if ci_member else "support_python" if support_member else None


def _member(item, *, allowed_modes):
    return (type(item) is TreeMember and _path(item.path) and _oid(item.oid)
            and type(item.mode) is str and item.mode in allowed_modes
            and type(item.size) is int and 0 <= item.size < 2**63)


def _admit(batch):
    if type(batch) is not AuthorizedPythonInput or type(batch.binding) is not RunBinding:
        raise ValueError("authoritative_python_input_required")
    identity = batch.binding
    if (not all(_identifier(getattr(identity, name)) for name in
                ("repository", "run_id", "evidence_ledger_id", "customer_id", "project_id"))
            or identity.repository.casefold() != NICO
            or not _oid(identity.commit_sha) or not _oid(identity.snapshot_tree_sha)):
        raise ValueError("python_measurement_binding_mismatch")
    selector = batch.selector
    if (not _member(selector, allowed_modes={"100644", "100755"})
            or selector.path != ".github/workflows/nico-ci.yml"
            or selector.oid != reviewed_selector_oid(identity)):
        raise ValueError("reviewed_ci_selector_required")
    if (type(batch.observed_supported_tree) is not tuple
            or not 0 < len(batch.observed_supported_tree) <= _MAX_ENTRIES):
        raise ValueError("bounded_tree_inventory_required")
    inventory, selected = {}, {}
    ci_count = support_count = 0
    for item in batch.observed_supported_tree:
        if (not _member(item, allowed_modes={"100644", "100755", "120000"})
                or item.path in inventory or not item.path.lower().endswith(SOURCE_SUFFIXES)):
            raise ValueError("invalid_or_duplicate_tree_member")
        inventory[item.path] = item
        role = _role(item.path)
        if role is not None and item.mode != "120000":
            selected[item.path] = (item, role)
            ci_count += role == "ci_python"
            support_count += role == "support_python"
    if ci_count > _CI_MAX or type(batch.captured) is not tuple or len(batch.captured) > len(selected):
        raise ValueError("bounded_python_input_required")
    captures, bytes_by_role = {}, Counter()
    for source in batch.captured:
        if (type(source) is not CapturedBlob or not _path(source.path) or source.path not in selected
                or source.path in captures or not _oid(source.oid) or type(source.data) is not bytes):
            raise ValueError("invalid_or_duplicate_python_capture")
        member, role = selected[source.path]
        per_file, per_role, _ = _LIMITS[role]
        if source.oid != member.oid or len(source.data) != member.size:
            raise ValueError("python_capture_identity_mismatch")
        bytes_by_role[role] += len(source.data)
        if len(source.data) > per_file or bytes_by_role[role] > per_role:
            raise ValueError("python_capture_input_limit")
        captures[source.path] = source.data
    tree_digest = _digest([
        (item.path, item.mode, item.oid, item.size) for _, item in sorted(inventory.items())
    ])
    return selected, captures, ci_count, support_count, tree_digest


def _measurement_digest(result, path, item):
    if (result.get("status") != "analyzed" or result.get("path") != path
            or result.get("method") != "python_ast" or result.get("language") != "python"):
        return None
    measures = []
    if type(result.get("functions")) is not list:
        return None
    for func in result["functions"]:
        values = tuple(func[key] for key in ("line", "end_line", "loc", "span_loc",
                                             "cyclomatic_complexity", "max_nesting"))
        if not all(type(n) is int and n >= 0 for n in values):
            return None
        measures.append(values)
    counts = tuple(result[key] for key in ("source_loc", "classes", "fan_out", "internal_fan_out"))
    if not all(type(n) is int and n >= 0 for n in counts):
        return None
    return _digest([METHOD, item.oid, counts, measures])


def measure_authorized_python(batch: AuthorizedPythonInput, *,
                              deadline: float) -> PythonMeasurementBatch:
    """Measure existing exact blobs. Deadline is monotonic, checked before
    and after each bounded file. This is not a preemptive parser timeout.
    """
    if type(deadline) not in {int, float} or not math.isfinite(deadline):
        raise ValueError("monotonic_deadline_required")
    start = time.monotonic()
    selected, captures, ci_count, support_count, tree_digest = _admit(batch)
    accepted, missed = [], Counter()
    for role in ("support_python", "ci_python"):
        per_file, _, seconds = _LIMITS[role]
        role_deadline = min(deadline, start + 10.0, time.monotonic() + seconds)
        for path, (item, actual_role) in sorted(selected.items()):
            if role != actual_role:
                continue
            if item.size > per_file:
                missed[role, "per_file_limit"] += 1
                continue
            if time.monotonic() >= role_deadline:
                missed[role, "deadline_unexamined"] += 1
                continue
            raw = captures.get(path)
            if raw is None:
                missed[role, "bytes_not_available"] += 1
                continue
            if hashlib.sha1(
                b"blob " + str(item.size).encode("ascii") + b"\0" + raw, usedforsecurity=False,
            ).hexdigest() != item.oid:
                missed[role, "blob_integrity"] += 1
                continue
            if raw.startswith((b"version https://git-lfs.github.com/spec/v1\n",
                               b"version https://git-lfs.github.com/spec/v1\r\n")):
                missed[role, "unresolved_lfs_pointer"] += 1
                continue
            try:
                result = _analyze_python(path, raw.decode("utf-8", errors="strict"))
                measured = _measurement_digest(result, path, item)
            except (UnicodeError, SyntaxError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
                measured = None
            if time.monotonic() >= role_deadline:
                missed[role, "deadline_unexamined"] += 1
            elif measured is None:
                missed[role, "measurement_unavailable"] += 1
            else:
                accepted.append(AcceptedMeasurement(hashlib.sha256(path.encode("utf-8")).hexdigest(),
                                                    item.oid, role, measured))
    accepted_members = tuple(sorted(accepted, key=lambda row: row.path_sha256))
    if len({row.path_sha256 for row in accepted_members}) != len(accepted_members):
        raise ValueError("python_membership_collision")
    eligible = (("ci_python", ci_count), ("support_python", support_count))
    misses = tuple((role, reason, count) for (role, reason), count in sorted(missed.items()))
    if sum(n for _, n in eligible) != len(accepted_members) + sum(n for _, _, n in misses):
        raise ValueError("python_membership_nonconservation")
    status = ("unavailable" if not accepted_members else
              "partial" if misses else "complete")
    commitment = _digest(["nico.exact-source-python-measurement.v1", asdict(batch.binding),
                          tree_digest, batch.selector.oid, METHOD, eligible, misses, status,
                          [asdict(row) for row in accepted_members]])
    return PythonMeasurementBatch(batch.binding, tree_digest, batch.selector.oid, METHOD,
                                  accepted_members, eligible, misses, status, commitment)
