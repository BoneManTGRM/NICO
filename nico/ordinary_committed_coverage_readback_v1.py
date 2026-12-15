"""Read a protected stage receipt without replaying source acquisition.

This is an internal renderer prerequisite, not authorization. The caller must
already have the real server-owned, verified run record and its exact scope
from the existing authorized loader. A plain document or a matching unkeyed
hash supplied by a caller cannot grant authority.
"""
from hmac import compare_digest
import re

from nico.comprehensive_run_record import validate_comprehensive_run_record
from nico.exact_source_python_measurement_v1 import NICO, RunBinding
from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport
from nico.ordinary_coverage_stage_commit_v1 import SPECIALIST_KEY, STAGE, STAGE_COMMIT_KEY, _valid_profile_gaps
from nico.ordinary_requester_capture_lease_v1 import _anonymous, _exact_snapshot
from nico.report_source_coverage_display_v1 import source_coverage_fraction, source_coverage_percentage
from nico.verified_complexity_view_v1 import _digest

_FIELDS = ("run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id")
_PROOF_HASHES = ("parent_claim_integrity_sha256", "parent_ticket_sha256", "profile_sha256",
                 "union_sha256", "python_batch_sha256", "projection_sha256")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_OID = re.compile(r"[0-9a-f]{40}")


def _hex(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None and bool(value.strip("0"))


def committed_ordinary_coverage(record, *, trusted_scope):
    """None is legacy only; a marked but inconsistent run cannot render."""
    if type(record) is not dict:
        raise ValueError("ordinary_coverage_record_required")
    stages = record.get("stage_results")
    stage = stages.get(STAGE) if type(stages) is dict else None
    if type(stage) is not dict or STAGE_COMMIT_KEY not in stage:
        return None
    if SPECIALIST_KEY in record:
        raise ValueError("ordinary_coverage_scope_conflict")
    try:
        return _read_projection(record, stages, stage, trusted_scope)
    except (TypeError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError("ordinary_coverage_committed_proof_invalid") from exc


def specialist_measurement(record, *, trusted_scope):
    """Counts only, inside existing protected custody. Never a render authority."""
    if type(record) is not dict or SPECIALIST_KEY not in record:
        return None
    stages = record["stage_results"]
    stage = stages[STAGE]
    if STAGE_COMMIT_KEY in stage:
        raise ValueError("ordinary_coverage_scope_conflict")
    _read_projection(record, stages, stage, trusted_scope, specialist=True)
    value = record[SPECIALIST_KEY]
    return {"measured": value["measured"], "observed_supported": value["observed_supported"],
            "meets_99_percent": value["meets_99_percent"], "score_effect": "none",
            "gap_counts": tuple(tuple(row) for row in value["gap_counts"])}


def _read_projection(record, stages, stage, trusted_scope, *, specialist=False):
    receipt = record[SPECIALIST_KEY] if specialist else stage[STAGE_COMMIT_KEY]
    identity = record["identity"]
    if (type(receipt) is not dict or type(trusted_scope) is not RunBinding
            or trusted_scope.repository.casefold() != NICO
            or any(identity.get(key) != getattr(trusted_scope, key) for key in _FIELDS)
            or not _hex(_OID, trusted_scope.commit_sha)
            or not _hex(_OID, trusted_scope.snapshot_tree_sha)
            or not _anonymous(record)
            or validate_comprehensive_run_record(record)["status"] != "valid"
            or STAGE not in record["completed_stages"]
            or stage.get("status") != "complete" or stage.get("stage_id") != STAGE
            or any(stage.get(key) != identity[key] for key in _FIELDS[:4])
            or receipt.get("schema") != (SPECIALIST_KEY if specialist else STAGE_COMMIT_KEY)
            or receipt.get("stage_id") != STAGE
            or any(not _hex(_SHA256, receipt.get(key)) for key in _PROOF_HASHES)):
        raise ValueError("ordinary_coverage_committed_authority_mismatch")
    claim, revision = receipt["parent_claim_revision"], receipt["committed_stage_revision"]
    sid = receipt["snapshot_id"]
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    if (type(claim) is not int or type(revision) is not int or type(record["revision"]) is not int
            or not 0 < claim < revision <= record["revision"] or revision != claim + 1
            or type(sid) is not str or not sid
            or not _exact_snapshot(snapshot, trusted_scope, sid)):
        raise ValueError("ordinary_coverage_committed_snapshot_mismatch")
    repo, complexity = stage["repository_evidence"], stage["complexity_evidence"]
    identity_fields = ("run_id", "repository", "customer_id", "project_id")
    if any(any(section.get(key) != identity[key] for key in identity_fields)
           or section.get("snapshot_id") != sid
           or section.get("snapshot_commit_sha") != trusted_scope.commit_sha
           or section.get("snapshot_tree_sha") != trusted_scope.snapshot_tree_sha
           or section.get("idempotent_reuse") is not False for section in (repo, complexity)):
        raise ValueError("ordinary_coverage_committed_stage_mismatch")
    profile = complexity["profile_coverage"]
    numerator, denominator = receipt["measured"], receipt["observed_supported"]
    original_count, excluded = profile["analyzed_source_files"], profile["complexity_excluded_source_files"]
    gaps = receipt["gap_counts"]
    if (type(profile) is not dict or not compare_digest(_digest(profile), receipt["profile_sha256"])
            or repo["file_evidence"]["profile_coverage"] != profile
            or profile.get("inventory_complete") is not True
            or profile.get("coverage_denominator_scope") != "complete_source_inventory"
            or any(type(v) is not int for v in (numerator, denominator, original_count, excluded,
                                               profile["observed_source_files"]))
            or not 0 < numerator <= denominator <= 20_000 or not 0 <= original_count <= numerator
            or not 0 <= excluded <= denominator or profile["observed_source_files"] != denominator
            or receipt["meets_99_percent"] is not (100 * numerator >= 99 * denominator)
            or receipt["meets_100_percent"] is not (numerator == denominator)
            or type(gaps) is not list or len(gaps) > 32
            or any(type(gap) is not list for gap in gaps)
            or not _valid_profile_gaps(
                profile, tuple(map(tuple, gaps)), measured=numerator, observed=denominator,
            )):
        raise ValueError("ordinary_coverage_committed_counts_mismatch")
    # Previously retained coverage profiles did not preserve an origin marker.
    # Validate any new marker against its digest-bound compiler population.
    from nico.repository_profile_coverage_v1 import verify_protected_compiler_profile

    verify_protected_compiler_profile(profile)
    alone = source_coverage_fraction(profile, "observed_source_files")
    alone_percent = source_coverage_percentage(profile, "observed_source_files", "whole_repository_coverage_percent")
    if type(alone_percent) not in (int, float):
        raise ValueError("ordinary_coverage_committed_original_count_invalid")
    projection = GeneratedCoverageExport(
        (trusted_scope.run_id, trusted_scope.repository, trusted_scope.commit_sha,
         trusted_scope.snapshot_tree_sha, trusted_scope.evidence_ledger_id,
         trusted_scope.customer_id, trusted_scope.project_id, STAGE, receipt["profile_sha256"]),
        (("Production files analyzed", original_count),
         ("Excluded from production scope", excluded),
         ("Whole supported-source coverage (%)", round(100 * numerator / denominator, 2)),
         ("Observed supported-source coverage fraction", f"{numerator} / {denominator}"),
         ("Production alone over all supported source (%)", alone_percent),
         ("Production alone over all supported source", alone),
         ("Distinct files with verified complexity", numerator)),
    )
    if not compare_digest(_digest(projection.payload()), receipt["projection_sha256"]):
        raise ValueError("ordinary_coverage_committed_projection_mismatch")
    return None if specialist else projection
