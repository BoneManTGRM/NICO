"""Private server-side projection contract; no trust is conferred by construction.

Only the authenticated evidence-ledger adapter may supply VerifiedComplexity.
Never construct it from an assessment request, a stored summary or self-hash.
Membership and inventory are immutable tuples; the caller must first bind
every accepted result to exact bytes, the immutable snapshot and the run.
"""
from dataclasses import dataclass
import hashlib
import json
import re

from nico.report_source_coverage_display_v1 import (
    source_coverage_fraction,
    source_coverage_percentage,
)


def _digest(value):
    # Preserve the original evidence-link hash encoding without importing a
    # producer that is not present on the protected revision.
    payload = json.dumps(value, ensure_ascii=True, separators=(",", ":"),
                         sort_keys=True, allow_nan=False)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()

_MAX = 20_000
_SHA = re.compile("[0-9a-f]{40}")


@dataclass(frozen=True)
class VerifiedComplexity:
    repository: str
    run_id: str
    commit_sha: str
    snapshot_tree_sha: str
    evidence_ledger_id: str
    customer_id: str
    project_id: str
    stage_id: str
    profile_sha256: str
    # Exhaustive supported paths, including unresolved and known non-code.
    # Each row: path, Git blob oid, authorized role.
    inventory: tuple[tuple[str, str, str], ...]
    # Accepted complexity observations ONLY. Not a CI selector or disposition.
    analyzed: tuple[tuple[str, str, str], ...]


def _oid(value):
    return type(value) is str and _SHA.fullmatch(value) and value != "0" * 40


def _projection(receipt, identity, stage_id, profile):
    if type(receipt) is not VerifiedComplexity or type(identity) is not dict or type(profile) is not dict:
        return None
    for key in ("run_id", "repository", "commit_sha", "snapshot_tree_sha",
                "evidence_ledger_id", "customer_id", "project_id"):
        actual = identity.get(key)
        if type(actual) is not str or not actual.strip() or actual != getattr(receipt, key):
            return None
    if (not _oid(receipt.commit_sha) or not _oid(receipt.snapshot_tree_sha)
            or not stage_id or stage_id != receipt.stage_id
            or profile.get("inventory_complete") is not True
            or profile.get("coverage_denominator_scope") != "complete_source_inventory"
            or type(receipt.inventory) is not tuple or type(receipt.analyzed) is not tuple
            or not 0 < len(receipt.analyzed) <= len(receipt.inventory) <= _MAX
            or receipt.profile_sha256 != _digest(profile)):
        return None
    inventory = {}
    roles = {"production", "ci_python", "support_python"}
    for item in receipt.inventory:
        if type(item) is not tuple or len(item) != 3 or any(type(v) is not str for v in item):
            return None
        path, oid, role = item
        if (type(path) is not str or not path or len(path) > 1000 or path in inventory
                or not _oid(oid) or role not in roles | {"unmeasured", "non_code"}):
            return None
        inventory[path] = (oid, role)
    accepted = set()
    production = set()
    for item in receipt.analyzed:
        if type(item) is not tuple or len(item) != 3 or any(type(v) is not str for v in item):
            return None
        path, oid, role = item
        if (role not in roles or path in accepted or inventory.get(path) != (oid, role)
                or (role != "production" and not path.endswith(".py"))):
            return None
        accepted.add(path)
        if role == "production":
            production.add(path)
    # A non-production path may only add credit outside the production set.
    excluded = sorted(p for p, (_, role) in inventory.items() if role != "production")
    counts = {"observed_source_files": len(inventory),
              "eligible_source_files": len(inventory) - len(excluded),
              "complexity_excluded_source_files": len(excluded),
              "analyzed_source_files": len(production)}
    if (any(type(profile.get(k)) is not int or profile[k] != n for k, n in counts.items())
            or sorted(production) != profile.get("analyzed_source_paths")
            or excluded != profile.get("complexity_excluded_paths")):
        return None
    return len(accepted), len(inventory)


def verified_fraction(receipt, identity, stage_id, profile):
    """None preserves the original production-only renderer, not a zero result."""
    try:
        return _projection(receipt, identity, stage_id, profile)
    except (TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        return None


COPY_ES = {
    "Production alone over all supported source (%)": "Solo producción entre todo el código compatible (%)",
    "Production alone over all supported source": "Solo producción entre todo el código compatible",
    "Production files analyzed": "Archivos de producción analizados",
    "Excluded from production scope": "Excluidos del alcance de producción",
    "Distinct files with verified complexity": "Archivos distintos con complejidad verificada",
}


def verified_coverage_rows(rows, *, verified_complexity=None, identity=None, stage_id=None, profile=None):
    """Overlay one generated profile table; fallback is the unchanged input.

    Only invoke with a freshly authority-bound object and exact identity from
    protected run state, before locale-specific projection. Never source the
    object or its identity from a report, request, or persisted render cache.
    """
    pair = verified_fraction(verified_complexity, identity, stage_id, profile)
    if pair is None:
        return rows

    whole_percent = "Whole supported-source coverage (%)"
    whole_fraction = "Observed supported-source coverage fraction"
    production_count = "Analyzed source files"
    excluded = "Excluded source files"
    target = (whole_percent, whole_fraction, production_count, excluded)
    if (type(rows) is not list
            or any(type(row) is not list or len(row) != 2 or type(row[0]) is not str for row in rows)):
        return rows
    labels = [label for label, _ in rows]
    if any(labels.count(label) != 1 for label in target) or any(label in COPY_ES for label in labels):
        return rows
    production_percent = source_coverage_percentage(
        profile, "observed_source_files", "whole_repository_coverage_percent")
    production_fraction = source_coverage_fraction(profile, "observed_source_files")
    if (type(production_percent) not in (int, float)
            or rows[labels.index(whole_percent)][1] != production_percent
            or rows[labels.index(whole_fraction)][1] != production_fraction
            or rows[labels.index(production_count)][1] != profile["analyzed_source_files"]
            or rows[labels.index(excluded)][1] != profile["complexity_excluded_source_files"]):
        return rows

    measured, denominator = pair
    changes = {
        whole_percent: [whole_percent, round(100 * measured / denominator, 2)],
        whole_fraction: [whole_fraction, f"{measured} / {denominator}"],
        production_count: ["Production files analyzed", profile["analyzed_source_files"]],
        excluded: ["Excluded from production scope", profile["complexity_excluded_source_files"]],
    }
    return [changes.get(label, [label, value]) for label, value in rows] + [
        ["Production alone over all supported source (%)", production_percent],
        ["Production alone over all supported source", production_fraction],
        ["Distinct files with verified complexity", measured],
    ]
