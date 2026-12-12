"""Private proof bridge for the authoritative isolated final-report process.

Selectors in spool input do not grant authority. The child resolves them against
the same server-owned PostgreSQL claim. Its sidecar is outside provider output
and is consumed only by the original parent coordinator before its existing CAS.
"""
from __future__ import annotations

from dataclasses import asdict
import base64
from hashlib import sha256
import re

from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRange, CoveragePageRequest, _page_plan, _validated_range
from nico.generated_coverage_render_scope_v1 import _exact_profile, generated_coverage_authority
from nico.ordinary_coverage_storage_snapshot_v1 import read_committed_coverage_for_active_final_claim
from nico.source_table_export_binding import _encoded
from nico.verified_complexity_view_v1 import _digest

_FIELDS = ("repository", "run_id", "commit_sha", "evidence_ledger_id", "customer_id", "project_id")
_CLAIM = {"run_id", "lease_id", "expected_revision", "expected_integrity", "expected_identity"}
_RANGE = {"locale", "projection_sha256", "first_page", "page_count", "artifact_sha256"}


def needs_isolated_coverage(context):
    stages = context.get("prior_stage_results") or {}
    source = stages.get("repository_and_delivery_evidence") or {}
    return "ordinary_verified_coverage_commit_v1" in source


def prepare_isolated_coverage(store, *, lease_id, context):
    """Caller is exclusively the existing coordinator after the render claim."""
    from nico.comprehensive_final_report_background_v1 import _marker_lease

    record = store.load(context["run_id"])
    identity = record["identity"]
    if _marker_lease(record) != lease_id or any(identity[field] != context[field] for field in _FIELDS):
        raise ValueError("isolated_coverage_parent_claim_mismatch")
    return {
        "run_id": identity["run_id"],
        "lease_id": lease_id,
        "expected_revision": record["revision"],
        "expected_integrity": record["integrity_sha256"],
        "expected_identity": {field: identity[field] for field in _FIELDS},
    }


def _read_projection(store, claim, context):
    if (type(claim) is not dict or set(claim) != _CLAIM or not needs_isolated_coverage(context)
            or type(claim["expected_identity"]) is not dict
            or claim["expected_identity"] != {field: context[field] for field in _FIELDS}):
        raise ValueError("isolated_coverage_claim_selectors_mismatch")
    return read_committed_coverage_for_active_final_claim(store, **claim)


def isolated_coverage_authority(app, claim, context):
    # Use the actual application store, not an address, mode, or principal
    # carried in renderer input. The PostgreSQL reader rejects every fallback.
    store = app.state.comprehensive_api_controller._service._store
    return generated_coverage_authority(_read_projection(store, claim, context))


def _final_package(coverage, result, context):
    package = result["report_package"]
    canonical = package["json"]
    locale = canonical["report_language"]
    expected = coverage.projection.payload()
    if _encoded(canonical.get("verified_source_coverage_presentation_v1")) != _encoded(expected):
        raise ValueError("isolated_coverage_final_projection_mismatch")
    scope = _exact_profile(canonical, expected)
    if locale not in {"en", "es-MX"} or locale != context["report_language"]:
        raise ValueError("isolated_coverage_final_locale_invalid")
    return package, CoveragePageRequest(coverage.projection, scope.profile, locale)


def child_coverage_receipt(coverage, result, claim, context):
    """After all worker wrappers, bind the actual returned draft artifact."""
    if result.get("status") != "complete":
        return None
    package, request = _final_package(coverage, result, context)
    composed = coverage.composed_ranges.get(request.locale)
    previous = coverage.finalized_source_ranges.get(request.locale)
    if type(composed) is not CoveragePageRange or type(previous) is not CoveragePageRange:
        raise ValueError("isolated_coverage_child_composer_receipt_missing")
    pdf = base64.b64decode(package["pdf_base64"], validate=True)
    digest = sha256(pdf).hexdigest()
    if digest != package.get("pdf_sha256"):
        raise ValueError("isolated_coverage_child_pdf_digest_mismatch")
    final = previous if previous.artifact_sha256 == digest else _validated_range(pdf, request)
    if final.projection_sha256 != composed.projection_sha256:
        raise ValueError("isolated_coverage_child_pdf_marker_mismatch")
    return {
        "claim_sha256": _digest(claim),
        "measurement_projection_sha256": _digest(coverage.projection.payload()),
        "canonical_truth_sha256": package["canonical_truth_sha256"],
        "composed": asdict(composed),
        "finalized": asdict(final),
    }


def _worker_range(value, *, locale, marker):
    if (type(value) is not dict or set(value) != _RANGE or value["locale"] != locale
            or value["projection_sha256"] != marker or type(value["first_page"]) is not int
            or value["first_page"] < 2 or type(value["page_count"]) is not int or value["page_count"] != 1
            or type(value["artifact_sha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["artifact_sha256"]) is None):
        raise ValueError("isolated_coverage_parent_range_invalid")
    return CoveragePageRange(**value)


def parent_verified_coverage_ranges(store, claim, context, result, receipt):
    """Rebind an owned child's exact output to the current prepublication claim."""
    if result.get("status") != "complete":
        return None
    projection = _read_projection(store, claim, context)
    pinned = (claim["lease_id"], claim["expected_revision"], claim["expected_integrity"])
    with generated_coverage_authority(projection, publication_claim=pinned) as state:
        package, request = _final_package(state, result, context)
        marker, _, _ = _page_plan(request)
        if (type(receipt) is not dict
                or set(receipt) != {"claim_sha256", "measurement_projection_sha256", "canonical_truth_sha256",
                                    "composed", "finalized"}
                or receipt["claim_sha256"] != _digest(claim)
                or receipt["measurement_projection_sha256"] != _digest(projection.payload())
                or receipt["canonical_truth_sha256"] != package["canonical_truth_sha256"]):
            raise ValueError("isolated_coverage_parent_receipt_invalid")
        composed = _worker_range(receipt["composed"], locale=request.locale, marker=marker)
        final = _worker_range(receipt["finalized"], locale=request.locale, marker=marker)
        page_count = package.get("pdf_page_count")
        if (final.artifact_sha256 != package.get("pdf_sha256")
                or type(page_count) is not int or final.first_page > page_count):
            raise ValueError("isolated_coverage_parent_pdf_binding_mismatch")
        # The validated result is what the parent publishes. Bind the exact
        # returned bytes after all child wrappers and before the publication CAS.
        pdf = base64.b64decode(package["pdf_base64"], validate=True)
        if _validated_range(pdf, request, expected_page=final.first_page, expected_count=page_count) != final:
            raise ValueError("isolated_coverage_parent_artifact_mismatch")
        state.composed_ranges[request.locale] = composed
        state.finalized_source_ranges[request.locale] = final
        return state
