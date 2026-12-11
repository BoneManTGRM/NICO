"""Bounded union of production and first-party test complexity observations.

The two lanes keep their own scopes. This report-only projection gives no
score, approval, security, or test-execution credit.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from collections.abc import Iterable, Mapping
from typing import Any

_PROFILE = "nico.combined-source-complexity-coverage.v1"
_SHA = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_LIMIT = 20_000


def _path(value: Any) -> bool:
    return (type(value) is str and 0 < len(value) <= 1000 and not value.startswith("/")
            and "\\" not in value and all(ord(ch) >= 32 and ord(ch) != 127 for ch in value)
            and all(piece not in {"", ".", "..", ".git"} for piece in value.split("/")))


def _paths(values: Iterable[str]) -> set[str]:
    result: set[str] = set()
    for value in values:
        if not _path(value) or value in result or len(result) >= _LIMIT:
            raise ValueError("combined_complexity_unverified_population")
        result.add(value)
    return result


def _digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _ci_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")


def _identities(rows: Iterable[tuple[str, str]], *, test_scope: bool = False) -> dict[str, str]:
    result: dict[str, str] = {}
    for path, blob_oid in rows:
        if (not _path(path) or len(result) >= _LIMIT or path in result
                or type(blob_oid) is not str or not _SHA.fullmatch(blob_oid)
                or blob_oid == "0" * 40 or (test_scope and not _ci_test_path(path))):
            raise ValueError("combined_complexity_unverified_member")
        result[path] = blob_oid
    return result


def _original_nico_cohort(observed: set[str], analyzed: set[str]) -> dict[str, Any]:
    # Owner-specific static reference; no Git fetch, raw names or source bytes.
    index = Path(__file__).parent / "report_evidence_data" / "nico-2eb666e7-supported-paths.json"
    with index.open("rb") as stream:
        raw = stream.read(300_001)
    if (len(raw) > 300_000 or hashlib.sha256(raw).hexdigest()
            != "69d7e77ca2c9bae61ea4b65a7e53d30bd116ad541500ef7bb473b313812c878a"):
        raise ValueError("original_complexity_baseline_unverified")
    data = json.loads(raw)
    cohort = set(data["path_sha256"])
    if (data["schema"] != "nico.fixed-observed-source-cohort.v1"
            or data["repository"] != "BoneManTGRM/NICO"
            or len(cohort) != 3_087 or len(data["path_sha256"]) != len(cohort)
            or not all(type(value) is str and _DIGEST.fullmatch(value) for value in cohort)
            or data["observed_supported_files"] != len(cohort)):
        raise ValueError("original_complexity_baseline_unverified")
    observed_ids = {hashlib.sha256(path.encode("utf-8")).hexdigest() for path in observed}
    analyzed_ids = {hashlib.sha256(path.encode("utf-8")).hexdigest() for path in analyzed}
    measured = len(cohort & analyzed_ids)
    original_present = len(cohort & observed_ids)
    return {
        "baseline_commit_sha": data["commit_sha"], "baseline_tree_sha": data["tree_sha"],
        "baseline_supported_files": len(cohort), "original_paths_present": original_present,
        "original_paths_analyzed": measured, "original_paths_not_analyzed": len(cohort) - measured,
        "current_paths_outside_original_cohort": len(observed_ids - cohort),
        "analyzed_current_paths_outside_original_cohort": len(analyzed_ids - cohort),
        "original_percent": round(100 * measured / len(cohort), 2),
        "original_meets_99_percent": 100 * measured >= 99 * len(cohort),
    }


def combined_complexity_coverage(*, binding: Mapping[str, Any],
                                 inventory: Mapping[str, Any],
                                 observed_paths: Iterable[str],
                                 production_evidence: Mapping[str, Any],
                                 production_analyzed_members: Iterable[tuple[str, str]],
                                 test_evidence: Mapping[str, Any],
                                 test_analyzed_members: Iterable[tuple[str, str]]) -> dict[str, Any]:
    """Project exact same-run observations admitted by the server-side collectors.

    Membership arguments are private trusted producer values, never strings
    supplied by a report client. No raw paths or content leave this projection.
    """
    identity_keys = ("run_id", "repository", "snapshot_commit_sha", "snapshot_tree_sha")
    identity = {key: binding.get(key) for key in identity_keys}
    if not all(type(value) is str and 0 < len(value) <= 256 for value in identity.values()):
        raise ValueError("combined_complexity_binding_missing")
    if not all(_SHA.fullmatch(identity[key]) and identity[key] != "0" * 40
               for key in ("snapshot_commit_sha", "snapshot_tree_sha")):
        raise ValueError("combined_complexity_revision_invalid")
    for record in (inventory, production_evidence, test_evidence):
        if any(record.get(key) != identity[key] for key in identity_keys):
            raise ValueError("combined_complexity_binding_mismatch")
    if inventory.get("inventory_complete") is not True:
        raise ValueError("combined_complexity_inventory_unverified")
    if (production_evidence.get("role") != "production_complexity"
            or test_evidence.get("role") != "first_party_ci_test_complexity"
            or test_evidence.get("method") != "python_ast_complexity"
            or test_evidence.get("tests_executed") is not False):
        raise ValueError("combined_complexity_measurement_unverified")
    observed = _paths(observed_paths)
    production = _identities(production_analyzed_members)
    tests = _identities(test_analyzed_members, test_scope=True)
    for record, members in ((production_evidence, production), (test_evidence, tests)):
        count = record.get("analyzed_files")
        if (type(count) is not int or count != len(members)
                or record.get("analyzed_members_sha256") != _digest(sorted(members.items()))):
            raise ValueError("combined_complexity_measurement_mismatch")
    if (type(inventory.get("observed_supported_files")) is not int
            or inventory["observed_supported_files"] != len(observed)
            or inventory.get("observed_paths_sha256") != _digest(sorted(observed))):
        raise ValueError("combined_complexity_inventory_mismatch")
    production_paths, test_paths = set(production), set(tests)
    union = production_paths | test_paths
    if not union <= observed or production_paths & test_paths:
        raise ValueError("combined_complexity_population_mismatch")
    denominator = len(observed)
    result = {
        "artifact_schema": _PROFILE, **identity,
        "scope": "observed_supported_source_combined_complexity",
        "observed_supported_files": denominator,
        "production_complexity_files": len(production_paths),
        "first_party_ci_test_complexity_files": len(test_paths),
        "combined_analyzed_files": len(union),
        "combined_unanalyzed_files": denominator - len(union),
        "combined_percent": round(100 * len(union) / denominator, 2) if denominator else None,
        # Compare integers so rounding cannot cause a false 99% pass.
        "meets_99_percent": bool(denominator and 100 * len(union) >= 99 * denominator),
        "observed_paths_sha256": inventory["observed_paths_sha256"],
        "production_members_sha256": production_evidence["analyzed_members_sha256"],
        "ci_test_members_sha256": test_evidence["analyzed_members_sha256"],
        "affects_production_score": False, "tests_executed": False,
    }
    if not all(_DIGEST.fullmatch(result[key]) for key in
               ("observed_paths_sha256", "production_members_sha256", "ci_test_members_sha256")):
        raise ValueError("combined_complexity_digest_invalid")
    if identity["repository"].casefold() == "bonemantgrm/nico":
        try:
            result["original_nico_cohort"] = _original_nico_cohort(observed, union)
        except (OSError, ValueError, KeyError, TypeError, UnicodeError):
            result["original_nico_cohort"] = {"status": "evidence_unavailable"}
    result["evidence_sha256"] = _digest(result)
    return result
