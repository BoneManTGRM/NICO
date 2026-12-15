"""Scope generated coverage presentation to one trusted report build.

Only the private compiler or retained-run authority may enter this scope with
a projection bound to the exact committed assessment. Never hydrate it from
serialized request, stage summary, package, or PDF data.
"""
import base64
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256

from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport, _KEY
from nico.source_table_export_binding import _encoded

_AUTHORITY = ContextVar("ordinary_verified_coverage_authority", default=None)
_RENDER = ContextVar("ordinary_verified_coverage_render", default=None)
_BINDING_FIELDS = ("run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id")
_HEADLINE = {
    "Analyzed source files",
    "Excluded source files",
    "Whole supported-source coverage (%)",
    "Observed supported-source coverage fraction",
    "Eligible-source analysis coverage (%)",
    "Eligible-source coverage fraction",
}


@dataclass
class _Authority:
    projection: GeneratedCoverageExport
    publication_claim: tuple[str, int, str] | None = None
    composed_ranges: dict = field(default_factory=dict)
    finalized_source_ranges: dict = field(default_factory=dict)


@dataclass(frozen=True)
class _Render:
    profile: dict
    binding: dict
    pending_receipts: list = field(default_factory=list)


@contextmanager
def generated_coverage_authority(projection, *, publication_claim=None):
    """Accept a private typed projection; callers must already prove authority."""
    if type(projection) is not GeneratedCoverageExport:
        raise ValueError("generated_coverage_authority_invalid")
    state = _Authority(projection, publication_claim)
    token = _AUTHORITY.set(state)
    try:
        yield state
    finally:
        _AUTHORITY.reset(token)


def _exact_profile(canonical, payload):
    from nico.verified_complexity_view_v1 import _digest

    identity = canonical.get("identity") or {}
    binding = payload["binding"]
    if (canonical.get("authorization_confirmed") is not True
            or any(identity.get(field) != binding[field] for field in _BINDING_FIELDS)
            or identity.get("snapshot_tree_sha", binding["snapshot_tree_sha"]) != binding["snapshot_tree_sha"]):
        raise ValueError("generated_coverage_report_identity_mismatch")
    owner = [stage for stage in canonical.get("stage_summaries") or ()
             if isinstance(stage, dict) and stage.get("stage_id") == binding["stage_id"]]
    if len(owner) != 1 or type(owner[0].get("profile_coverage")) is not dict:
        raise ValueError("generated_coverage_report_profile_owner_missing")
    profile = owner[0]["profile_coverage"]
    if _digest(profile) != binding["profile_sha256"]:
        raise ValueError("generated_coverage_report_profile_mismatch")
    return _Render(profile, binding)


def attach_generated_coverage(canonical):
    state = _AUTHORITY.get()
    if state is not None:
        payload = state.projection.payload()
        _exact_profile(canonical, payload)
        if _KEY in canonical:
            raise ValueError("generated_coverage_report_payload_already_present")
        canonical[_KEY] = payload


def begin_generated_coverage_render(canonical):
    state = _AUTHORITY.get()
    if state is None:
        if _KEY in canonical:
            raise ValueError("generated_coverage_report_authority_missing")
        return _RENDER.set(None)
    payload = state.projection.payload()
    if _encoded(canonical.get(_KEY)) != _encoded(payload):
        raise ValueError("generated_coverage_report_payload_unbound")
    return _RENDER.set(_exact_profile(canonical, payload))


def end_generated_coverage_render(token):
    _RENDER.reset(token)


def localized_coverage_label_es(text):
    if _RENDER.get() is None:
        return None
    from nico.verified_complexity_view_v1 import COPY_ES

    return COPY_ES.get(text)


def generated_coverage_table_rows(stage, rows):
    """Update one existing canonical table; retain non-headline diagnostics."""
    render = _RENDER.get()
    if render is None:
        return rows
    from nico.verified_complexity_view_v1 import _digest

    if _digest(stage["profile_coverage"]) != render.binding["profile_sha256"]:
        raise ValueError("generated_coverage_conflicting_profile_population")
    keep = [row for row in rows if row[0] not in _HEADLINE]
    if stage.get("stage_id") != render.binding["stage_id"]:
        return keep
    eligible = [row for row in rows if row[0] in {
        "Eligible-source analysis coverage (%)", "Eligible-source coverage fraction",
    }]
    return [*keep, *eligible, *(list(row) for row in _AUTHORITY.get().projection.rows)]


def generated_body_pdf_rows(table):
    """The reserved reviewed page owns the six coverage headline metrics."""
    if _RENDER.get() is None or table["title"] != "Bounded profile coverage":
        return table["rows"]
    from nico.verified_complexity_view_v1 import COPY_ES

    return [row for row in table["rows"] if row[0] not in _HEADLINE and row[0] not in COPY_ES]


def coverage_composition_arguments(canonical, *, spanish, receipt):
    render = _RENDER.get()
    if render is None:
        if _KEY in canonical:
            raise ValueError("generated_coverage_composition_authority_missing")
        return {}
    from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRequest

    expected = _AUTHORITY.get().projection
    if _encoded(canonical.get(_KEY)) != _encoded(expected.payload()):
        raise ValueError("generated_coverage_composition_payload_unbound")
    return {
        "coverage_page": CoveragePageRequest(expected, render.profile, "es-MX" if spanish else "en"),
        "coverage_receipt": receipt,
    }


def retain_coverage_composer_receipt(receipt):
    if _RENDER.get() is None:
        return
    if len(receipt) != 1:
        raise ValueError("generated_coverage_composition_receipt_missing")
    pending = _RENDER.get().pending_receipts
    if pending:
        raise ValueError("generated_coverage_composition_receipt_duplicate")
    pending.extend(receipt)


def validate_rendered_generated_coverage(source_tables, finalized):
    render = _RENDER.get()
    if render is None:
        from nico.source_table_export_binding import validate_source_table_evidence
        if _KEY in (finalized.get("json") or {}):
            raise ValueError("generated_coverage_export_authority_missing")
        return validate_source_table_evidence(source_tables, finalized)
    from nico.generated_coverage_export_binding_v1 import validate_generated_coverage_export
    from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRequest, _validated_range

    state = _AUTHORITY.get()
    proof = validate_generated_coverage_export(
        state.projection, finalized, expected_source_tables=source_tables,
    )
    if len(render.pending_receipts) != 1:
        raise ValueError("generated_coverage_final_composer_receipt_missing")
    composed = render.pending_receipts[0]
    canonical = finalized["json"]
    if canonical.get("report_language") != composed.locale:
        raise ValueError("generated_coverage_final_locale_mismatch")
    pdf = base64.b64decode(finalized["pdf_base64"], validate=True)
    if sha256(pdf).hexdigest() != finalized["pdf_sha256"]:
        raise ValueError("generated_coverage_final_pdf_digest_mismatch")
    # Navigation may insert a TOC. Verify the exact owner tag and scoped rows
    # again in the finalized approved-source edition before exposing a receipt.
    request = CoveragePageRequest(state.projection, render.profile, composed.locale)
    checked = _validated_range(pdf, request)
    if checked.projection_sha256 != composed.projection_sha256:
        raise ValueError("generated_coverage_final_projection_mismatch")
    state.composed_ranges[composed.locale] = composed
    state.finalized_source_ranges[composed.locale] = checked
    return proof
