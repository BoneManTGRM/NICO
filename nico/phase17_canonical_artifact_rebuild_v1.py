from __future__ import annotations

import base64
import hashlib
import io
from nico.report_json_copy import deepcopy, copy_with_tree_ownership
from nico.report_pdf_text import pdf_text_cache_scope
from nico.report_delivery_timing_v1 import report_delivery_phase, report_delivery_phase_scope
from collections.abc import Mapping
from typing import Any

from pypdf import PdfReader
from nico.pdf_cap_failure_diagnostics import record_pdf_boundary

from nico.canonical_section_status_v1 import normalize_report_package
from nico.client_pdf_status_sanitizer_v1 import sanitize_client_pdf_status
from nico.client_text_status_sanitizer_v1 import sanitize_client_text_status
from nico.comprehensive_automated_draft_cross_format_v1 import (
    install_automated_draft_cross_format_contract,
)
from nico.comprehensive_client_surface_structure_cleanup_v1 import (
    install_client_surface_structure_cleanup_v1,
    project_client_stage_summaries,
)
from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
from nico.comprehensive_client_truth_canonical_v2 import (
    install_comprehensive_client_truth_canonical_v2,
)
from nico.comprehensive_compact_design_marker_v1 import (
    install_compact_design_marker_gate,
)
from nico.comprehensive_decision_summary_truth_v1 import (
    install_comprehensive_decision_summary_truth_v1,
)
from nico.comprehensive_executive_summary_semantic_truth_v1 import (
    install_comprehensive_executive_summary_semantic_truth_v1,
)
from nico.comprehensive_human_review_package_cleanup_v1 import (
    install_comprehensive_human_review_package_cleanup_v1,
)
from nico.comprehensive_human_review_package_cleanup_compat_v1 import (
    install_comprehensive_human_review_package_cleanup_compat_v1,
)
from nico.comprehensive_human_review_worksheet_title_contract_v1 import (
    install_human_review_worksheet_title_contract_v1,
)
from nico.comprehensive_incomplete_analyzer_summary_v1 import (
    install_comprehensive_incomplete_analyzer_summary,
)
from nico.comprehensive_markdown_identity_v1 import (
    install_comprehensive_markdown_identity_v1,
)
from nico.comprehensive_pdf_navigation_titles_v1 import (
    install_comprehensive_pdf_navigation_titles_v1,
)
from nico.comprehensive_placeholder_sanitization_v1 import (
    install_comprehensive_placeholder_sanitization,
)
from nico.comprehensive_platform_parity_summary_v1 import (
    install_comprehensive_platform_parity_summary,
)
from nico.comprehensive_rendered_package_reuse_v1 import (
    install_comprehensive_rendered_package_reuse_v1,
)
from nico.comprehensive_report_clarity_v1 import (
    install_comprehensive_report_clarity,
)
from nico.comprehensive_score_presence_truth_v1 import (
    install_comprehensive_score_presence_truth_v1,
)
from nico.comprehensive_spanish_generated_at_v1 import (
    install_comprehensive_spanish_generated_at_v1,
)
from nico.comprehensive_truth_diagnostics_v1 import (
    install_comprehensive_truth_diagnostics_v1,
)
from nico.comprehensive_zero_incomplete_validation_v1 import (
    install_comprehensive_zero_incomplete_validation_v1,
)
from nico.production_report_truth_gate_v1 import reconcile_production_report_truth
from nico.scanner_command_repair_v1 import install_scanner_command_repair
from nico.scanner_evidence_contract_v2 import install_scanner_evidence_contract_v2
from nico.v2_authoritative_premium_report import VERSION, install_pipeline_projection
from nico.v2_authoritative_review_gate import install_authoritative_review_gate
from nico.v2_automated_draft_quality_compat_v3 import (
    install_automated_draft_quality_compat,
    repair_localized_rendered_report,
    repair_rendered_report,
)
from nico.v2_client_ready_truth_projection_v1 import install_client_ready_truth_projection
from nico.v2_pdf_control_character_guard import install_pdf_control_character_guard
from nico.v2_report_quality_repairs import _is_spanish, repair_canonical_truth
from nico.v2_single_pass_premium_report import rebuild_single_pass_premium_artifacts

# Repair concrete scanner commands before wrapping execution evidence. This keeps
# Bandit configuration deterministic and preserves one fail-closed scanner chain.
_SCANNER_COMMAND_REPAIR = install_scanner_command_repair()
_SCANNER_EVIDENCE_CONTRACT = install_scanner_evidence_contract_v2()
_AUTOMATED_DRAFT_CROSS_FORMAT = install_automated_draft_cross_format_contract()
_AUTOMATED_DRAFT_QUALITY_COMPAT = install_automated_draft_quality_compat()
_CANONICAL_CLIENT_TRUTH = install_comprehensive_client_truth_canonical_v2()
_SPANISH_GENERATED_AT = install_comprehensive_spanish_generated_at_v1()
_SCORE_PRESENCE_TRUTH = install_comprehensive_score_presence_truth_v1()
_TRUTH_DIAGNOSTICS = install_comprehensive_truth_diagnostics_v1()
_ZERO_INCOMPLETE_VALIDATION = install_comprehensive_zero_incomplete_validation_v1()
_DECISION_SUMMARY_TRUTH = install_comprehensive_decision_summary_truth_v1()
_MARKDOWN_IDENTITY = install_comprehensive_markdown_identity_v1()
_PDF_NAVIGATION_TITLES = install_comprehensive_pdf_navigation_titles_v1()
_RENDERED_PACKAGE_REUSE = install_comprehensive_rendered_package_reuse_v1()
_INCOMPLETE_ANALYZER_SUMMARY = install_comprehensive_incomplete_analyzer_summary()
_PLATFORM_PARITY_SUMMARY = install_comprehensive_platform_parity_summary()
_PLACEHOLDER_SANITIZATION = install_comprehensive_placeholder_sanitization()
_REPORT_CLARITY = install_comprehensive_report_clarity()
_COMPACT_DESIGN_MARKER_GATE = install_compact_design_marker_gate()
install_pipeline_projection()
install_client_ready_truth_projection()
_AUTHORITATIVE_REVIEW_GATE = install_authoritative_review_gate()
_PDF_CONTROL_CHARACTER_GUARD = install_pdf_control_character_guard()
_EXECUTIVE_SUMMARY_SEMANTIC_TRUTH = (
    install_comprehensive_executive_summary_semantic_truth_v1()
)
# Install last after every renderer, compatibility layer, manifest, navigation,
# and semantic-truth extension so the final exact-artifact boundary validates the
# cleaned human-review package.
_HUMAN_REVIEW_PACKAGE_CLEANUP = (
    install_comprehensive_human_review_package_cleanup_v1()
)
_HUMAN_REVIEW_PACKAGE_CLEANUP_COMPAT = (
    install_comprehensive_human_review_package_cleanup_compat_v1()
)
_HUMAN_REVIEW_WORKSHEET_TITLE_CONTRACT = (
    install_human_review_worksheet_title_contract_v1()
)

_PHASE2_REVIEW_TRUTH_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (
        "Score effect: assurance-only until triaged.",
        "Score effect: assurance-only while authorized human disposition remains pending; NICO technical-triage status is reported separately.",
    ),
    (
        "Assurance-only until triaged",
        "Human disposition pending; NICO technical-triage status is reported separately",
    ),
    (
        "Efecto en puntuación: solo aseguramiento hasta completar la revisión.",
        "Efecto en la puntuación: solo aseguramiento mientras la disposición humana autorizada siga pendiente; el estado del triaje técnico de NICO se informa por separado.",
    ),
)


def _phase2_review_truth_text(value: str) -> str:
    output = str(value or "")
    for previous, replacement in _PHASE2_REVIEW_TRUTH_REPLACEMENTS:
        output = output.replace(previous, replacement)
    return output


def _phase2_review_truth_node(value: Any) -> Any:
    """Synchronize Phase 2 triage/disposition terminology without changing evidence."""

    if isinstance(value, str):
        return _phase2_review_truth_text(value)
    if isinstance(value, list):
        return [_phase2_review_truth_node(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_phase2_review_truth_node(item) for item in value)
    if isinstance(value, Mapping):
        return {
            str(key): _phase2_review_truth_node(item)
            for key, item in value.items()
        }
    return value


def _rewrite_phase2_review_truth_pdf(pdf: bytes) -> bytes:
    """Repair only stale Phase 2 review wording in the already-rendered PDF."""

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ByteStringObject, ContentStream, TextStringObject

    reader = PdfReader(io.BytesIO(pdf))
    writer = PdfWriter()
    for source_page in reader.pages:
        writer.add_page(source_page)
        page = writer.pages[-1]
        stream = ContentStream(page.get_contents(), writer)
        changed = False
        for operands, operator in stream.operations:
            if operator in {b"Tj", b"'", b'"'}:
                targets = operands
            elif operator == b"TJ" and operands:
                targets = operands[0]
            else:
                continue
            for index, operand in enumerate(targets):
                if isinstance(operand, TextStringObject):
                    original = str(operand)
                    updated = _phase2_review_truth_text(original)
                    if updated != original:
                        targets[index] = TextStringObject(updated)
                        changed = True
                elif isinstance(operand, ByteStringObject):
                    original = bytes(operand)
                    updated = original
                    for previous, replacement in _PHASE2_REVIEW_TRUTH_REPLACEMENTS:
                        for encoding in ("utf-8", "latin-1"):
                            try:
                                updated = updated.replace(
                                    previous.encode(encoding),
                                    replacement.encode(encoding),
                                )
                            except UnicodeEncodeError:
                                continue
                    if updated != original:
                        targets[index] = ByteStringObject(updated)
                        changed = True
        if changed:
            page.replace_contents(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _reconcile(package: Mapping[str, Any]) -> dict[str, Any]:
    """Keep numeric score bands and assurance state separate after each truth pass."""

    return normalize_report_package(reconcile_production_report_truth(package))


def _sanitize_published_artifacts(package: Mapping[str, Any]) -> dict[str, Any]:
    # This is the last mutable cross-format boundary before exact artifact hashes are
    # bound. Repair the narrow Phase 2 wording here so JSON/CSV/text/PDF cannot diverge.
    result = deepcopy(dict(_phase2_review_truth_node(package)))
    pdf = base64.b64decode(str(result.get("pdf_base64") or ""))
    record_pdf_boundary('sanitizer_input', pdf)
    pdf = sanitize_client_pdf_status(pdf)
    record_pdf_boundary('sanitizer_output', pdf)
    pdf = _rewrite_phase2_review_truth_pdf(pdf)
    markdown = _phase2_review_truth_text(
        sanitize_client_text_status(str(result.get("markdown") or ""))
    )
    rendered_html = _phase2_review_truth_text(
        sanitize_client_text_status(str(result.get("html") or ""))
    )
    page_count = len(PdfReader(io.BytesIO(pdf)).pages)
    result.update(
        {
            "pdf_base64": base64.b64encode(pdf).decode("ascii"),
            "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
            "markdown": markdown,
            "markdown_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
            "html": rendered_html,
            "html_sha256": hashlib.sha256(rendered_html.encode("utf-8")).hexdigest(),
            "pdf_page_count": page_count,
            "core_report_page_count": page_count,
            "final_package_page_count": page_count,
        }
    )
    completion = deepcopy(dict(result.get("client_report_completion") or {}))
    completion.update(
        {
            "unapproved_finality_removed_from_pdf_headers": True,
            "automated_draft_grammar_normalized": True,
            "canonical_incomplete_analyzer_summary_retained": True,
            "canonical_platform_parity_summary_retained": True,
            "parser_placeholders_absent": True,
            "candidate_section_summaries_deduplicated": True,
            "review_candidate_status_requires_human_review": True,
            "phase2_review_truth_language_synchronized": True,
            "technical_triage_separate_from_human_disposition": True,
            "exact_source_complexity_truth_reconciled": bool(
                completion.get("exact_source_complexity_truth_reconciled")
            ),
            "compact_evidence_summary_design_marker_retained": True,
            "retired_raw_evidence_appendix_absent": True,
            "page_count": page_count,
        }
    )
    result["client_report_completion"] = completion
    return result


def _reassert_terminal_report_language_authority() -> dict[str, Any]:
    """Rebind language truth after every mutable render/compatibility extension."""

    from nico.comprehensive_terminal_report_language_authority_v83 import (
        install_comprehensive_terminal_report_language_authority_v83,
    )

    state = install_comprehensive_terminal_report_language_authority_v83()
    required = (
        "persisted_run_identity_outranks_root_projection",
        "final_truth_language_bound",
        "final_truth_ci_markers_bound",
        "final_truth_ci_lines_bound",
        "final_surface_validator_bound",
        "independent_markdown_html_pdf_validation",
        "mixed_language_structural_markers_fail_closed",
        "human_review_required",
    )
    missing = [flag for flag in required if state.get(flag) is not True]
    if state.get("client_delivery_allowed") is not False:
        missing.append("client_delivery_allowed_false")
    if missing:
        raise RuntimeError(
            "phase17_terminal_report_language_authority_incomplete:"
            + ",".join(missing)
        )
    return state


def _populate_premium_stage_summaries(package: Mapping[str, Any]) -> dict[str, Any]:
    """Derive the final stage population without rendering Markdown, HTML, or PDF.

    ``install_client_surface_structure_cleanup_v1`` binds the premium stage builder
    before this helper is called. Using that same runtime builder preserves the exact
    stage population and client-surface cleanup that the old first render produced,
    while avoiding an entire throw-away Spanish Markdown/HTML/PDF render.
    """

    from nico import v2_premium_report_renderer as premium

    result, owned_tree = copy_with_tree_ownership(dict(package))
    canonical = (
        (result["json"] if owned_tree else deepcopy(dict(result.get("json") or {})))
        if isinstance(result.get("json"), Mapping)
        else {}
    )
    stages = [
        deepcopy(dict(item))
        for item in premium._canonical_stages(canonical)
        if isinstance(item, Mapping)
    ]
    assessment = (
        deepcopy(dict(canonical.get("assessment") or {}))
        if isinstance(canonical.get("assessment"), Mapping)
        else {}
    )
    canonical["stage_summaries"] = deepcopy(stages)
    assessment["stage_summaries"] = deepcopy(stages)
    canonical["assessment"] = assessment
    result["json"] = canonical
    return result


@report_delivery_phase("artifact_preparation")
def _prepare_client_artifact_package(
    package: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply the canonical pre-render pipeline without creating artifact bodies."""

    from nico import client_report_completion_v2 as completion

    with report_delivery_phase_scope("prep_reconcile"):
        reconciled = _phase2_review_truth_node(_reconcile(package))
    with report_delivery_phase_scope("prep_truth_repair"):
        prepared = repair_canonical_truth(reconciled)
    with report_delivery_phase_scope("prep_reconcile"):
        prepared = _phase2_review_truth_node(_reconcile(prepared))
    with report_delivery_phase_scope("prep_installed_completion"):
        # Normalize structured evidence before any presentation renderer can stringify it.
        install_client_surface_structure_cleanup_v1()
        prepared = completion.prepare_client_report_package(prepared)
    with report_delivery_phase_scope("prep_stage_projection"):
        install_client_surface_structure_cleanup_v1()
        install_human_review_worksheet_title_contract_v1()
        prepared = _populate_premium_stage_summaries(prepared)
        prepared = _phase2_review_truth_node(project_client_stage_summaries(prepared))
        install_human_review_worksheet_title_contract_v1()
    with report_delivery_phase_scope("prep_coverage"):
        from nico.comprehensive_human_evidence_report_v2 import refresh_stakeholder_classification
        from nico.comprehensive_coverage_reconciliation_v1 import reconcile_report_coverage
        prepared["json"] = refresh_stakeholder_classification(prepared.get("json") or {})
        prepared["json"] = reconcile_report_coverage(prepared["json"])
        from nico.comprehensive_finding_roadmap_v1 import rebind_generated_roadmap
        prepared["json"] = rebind_generated_roadmap(prepared["json"])
    from nico.candidate_investigation_finalization_v1 import finalize_investigation
    prepared['json'] = finalize_investigation(prepared['json'])
    return prepared


_SCANNER_REGISTER_FIELD = "canonical_scanner_finding_register"


def _bounded_localized_preparation_input(
    package: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any] | None, dict[str, Any] | None]:
    """Keep retained raw scanner payloads out of an already-finalized render pass.

    A terminal canonical report can retain many megabytes of exact scanner candidates
    under ``assessment.canonical_scanner_finding_register.findings``.  Those raw
    candidates are canonical evidence, but the client renderer consumes the already
    synchronized remediation register plus the scanner register's bounded totals,
    triage, lineage, and workload metadata.  Re-running the complete preparation chain
    over every retained candidate made one Copy-Markdown request exceed 30 seconds.

    Compact only canonicals that carry the final-publication contracts proving those
    client projections were synchronized.  The complete register is reattached to the
    returned canonical after Markdown rendering, so canonical truth is never removed
    from the durable or returned package.  Older or partial packages retain the full
    preparation path unchanged.
    """

    canonical = package.get("json") if isinstance(package.get("json"), Mapping) else {}
    assessment = (
        canonical.get("assessment")
        if isinstance(canonical.get("assessment"), Mapping)
        else {}
    )
    register = (
        assessment.get(_SCANNER_REGISTER_FIELD)
        if isinstance(assessment.get(_SCANNER_REGISTER_FIELD), Mapping)
        else None
    )
    findings = register.get("findings") if isinstance(register, Mapping) else None
    pipeline = (
        canonical.get("v2_pipeline_contract")
        if isinstance(canonical.get("v2_pipeline_contract"), Mapping)
        else {}
    )
    prepublication = (
        canonical.get("v2_prepublication_contract")
        if isinstance(canonical.get("v2_prepublication_contract"), Mapping)
        else {}
    )
    client_register = canonical.get("client_finding_remediation_register")
    candidate_record_count = register.get("candidate_record_count") if register else None
    eligible = bool(
        isinstance(register, Mapping)
        and isinstance(findings, list)
        and findings
        and isinstance(client_register, Mapping)
        and pipeline.get("authoritative_premium_truth_projection") is True
        and pipeline.get("structured_finding_remediation_register") is True
        and pipeline.get("full_evidence_retained_outside_client_pdf") is True
        and prepublication.get("final_register_count_synchronized_before_render")
        is True
        and prepublication.get("comprehensive_client_truth_final_version")
        == "nico.comprehensive-client-truth-final.v1"
        and register.get("count_parity_verified") is True
        and register.get("candidate_record_count_matches_raw") is True
        and register.get("raw_payload_retention_complete") is True
        and register.get("mutually_exclusive_dispositions_verified") is True
        and register.get("projection_redaction_preserves_source_fingerprints") is True
        and isinstance(candidate_record_count, int)
        and not isinstance(candidate_record_count, bool)
        and candidate_record_count == len(findings)
    )
    if not eligible:
        return package, None, None

    compact_register = {
        str(key): deepcopy(value)
        for key, value in register.items()
        if str(key) != "findings"
    }
    # Invocation-local display metadata; restoration removes this with the
    # compact projection and verifies it was not changed during rendering.
    compact_register["_render_population_count"] = len(findings)
    render_register = dict(compact_register)
    render_register["findings"] = []
    render_assessment = dict(assessment)
    render_assessment[_SCANNER_REGISTER_FIELD] = render_register
    render_canonical = dict(canonical)
    render_canonical["assessment"] = render_assessment
    render_package = dict(package)
    render_package["json"] = render_canonical
    return render_package, register, compact_register


@report_delivery_phase("markdown_render")
def build_localized_markdown_projection(
    package: Mapping[str, Any],
) -> dict[str, Any]:
    """Render the complete client Markdown surface without non-Markdown artifacts."""

    from nico import client_report_completion_v2 as completion
    from nico import comprehensive_rendered_ci_boundary_producer_v79 as rendered_ci
    from nico import v2_premium_report_renderer as premium
    from nico.client_text_status_sanitizer_v1 import sanitize_client_text_status
    from nico.comprehensive_ci_boundary_compat_v74 import (
        repair_ci_operational_markdown,
    )
    from nico.comprehensive_exact_artifact_hash_binding_v1 import _manifest_guide
    from nico.comprehensive_four_phase_model_v1 import (
        apply_four_phase_program,
        repair_four_phase_markdown,
    )
    from nico.comprehensive_spanish_final_report_runtime_cache_v94 import (
        release_comprehensive_spanish_render_input_cache_v94,
    )
    from nico.v2_authoritative_review_gate import ensure_authoritative_review_gate

    try:
        preparation_input, retained_register, compact_register = (
            _bounded_localized_preparation_input(package)
        )
        prepared = _prepare_client_artifact_package(preparation_input)
        canonical = (
            deepcopy(dict(prepared.get("json") or {}))
            if isinstance(prepared.get("json"), Mapping)
            else {}
        )
        if not canonical:
            raise ValueError("localized_markdown_prepared_canonical_required")
        identity = (
            deepcopy(dict(canonical.get("identity") or {}))
            if isinstance(canonical.get("identity"), Mapping)
            else {}
        )
        generated_at = premium._canonical_generated_at(canonical)
        identity["generated_at"] = generated_at
        identity["generation_timestamp"] = generated_at
        canonical["identity"] = identity
        canonical["generated_at"] = generated_at
        canonical["generation_timestamp"] = generated_at
        assessment = (
            deepcopy(dict(canonical.get("assessment") or {}))
            if isinstance(canonical.get("assessment"), Mapping)
            else {}
        )
        if compact_register is not None:
            assessment[_SCANNER_REGISTER_FIELD] = compact_register
        stages = premium._canonical_stages(canonical)
        canonical["stage_summaries"] = deepcopy(stages)
        assessment["stage_summaries"] = deepcopy(stages)
        canonical["assessment"] = assessment
        register = canonical["client_finding_remediation_register"]
        spanish = _is_spanish(canonical)
        score_summary = premium._score_summary_markdown(
            assessment,
            spanish=spanish,
        )
        if spanish:
            markdown = premium._spanish_markdown(canonical)
            marker = "## Resumen ejecutivo"
        else:
            markdown = premium._markdown(
                dict(identity),
                dict(assessment),
                stages,
                generated_at,
            ).replace(
                "DRAFT — HUMAN REVIEW REQUIRED — CLIENT DELIVERY NOT AUTHORIZED",
                f"{premium.EN_BOUNDARY} — CLIENT DELIVERY NOT AUTHORIZED",
            )
            marker = "## Executive Decision Brief"
        markdown = (
            markdown.replace(marker, f"{score_summary}\n{marker}", 1)
            if marker in markdown
            else f"{score_summary}\n{markdown}"
        )
        markdown = ensure_authoritative_review_gate(
            markdown,
            canonical,
            spanish=spanish,
        ).strip() + "\n"
        markdown = sanitize_client_text_status(markdown)
        markdown = repair_ci_operational_markdown(
            markdown,
            canonical,
            spanish=spanish,
        )
        markdown = completion.compact_client_markdown(
            markdown,
            canonical,
            register,
            spanish=spanish,
        )
        markdown = completion._normalize_unapproved_language(
            completion.merge_review_companion_markdown(
                markdown,
                canonical,
                spanish=spanish,
            )
        )
        markdown = rendered_ci._strip_boundary_lines(markdown)
        markdown = repair_ci_operational_markdown(
            markdown,
            canonical,
            spanish=spanish,
        )
        canonical = apply_four_phase_program(canonical)
        markdown = repair_four_phase_markdown(
            markdown,
            canonical,
            spanish=spanish,
        )
        markdown = (
            markdown.rstrip()
            + "\n\n"
            + _manifest_guide(canonical["identity"])
        )
        markdown_text = markdown
        if retained_register is not None:
            returned_assessment = dict(canonical.get("assessment") or {})
            returned_assessment[_SCANNER_REGISTER_FIELD] = retained_register
            canonical["assessment"] = returned_assessment
        return {
            "json": canonical,
            "markdown": markdown_text,
            "markdown_sha256": hashlib.sha256(
                markdown_text.encode("utf-8")
            ).hexdigest(),
            "response_bounded": True,
            "html_rendered": False,
            "pdf_rendered": False,
            "assessment_rerun": False,
        }
    finally:
        release_comprehensive_spanish_render_input_cache_v94()


@pdf_text_cache_scope()
def rebuild_client_artifacts(package: Mapping[str, Any]) -> dict[str, Any]:
    """Build one bounded client package from canonical finding and scanner truth.

    Publication extensions patch ``client_report_completion_v2`` at runtime. Use
    the module attributes at execution time rather than stale function references
    captured when this module was imported. This guarantees that the final
    canonical truth pass occurs before rendering and that the final cross-format
    validator and exact-artifact manifest gate execute after sanitization.
    """

    from nico import client_report_completion_v2 as completion
    from nico.source_table_export_binding import capture_source_table_evidence
    from nico.generated_coverage_render_scope_v1 import (
        begin_generated_coverage_render,
        end_generated_coverage_render,
        validate_rendered_generated_coverage,
    )
    from nico.comprehensive_spanish_final_report_runtime_cache_v94 import (
        release_comprehensive_spanish_render_input_cache_v94,
    )

    coverage_scope = begin_generated_coverage_render(package.get("json") or {})
    try:
        source_tables = capture_source_table_evidence(package.get("json") or {})
        prepared = _prepare_client_artifact_package(package)
        with report_delivery_phase_scope("artifact_render"):
            rendered = rebuild_single_pass_premium_artifacts(prepared)
        record_pdf_boundary('premium_return', rendered.get('pdf_base64'), encoded=True)

        canonical = rendered.get("json") if isinstance(rendered.get("json"), Mapping) else {}
        repaired = (
            repair_localized_rendered_report(rendered)
            if _is_spanish(canonical)
            else repair_rendered_report(rendered)
        )
        if repaired.get("report_quality_repair_status") == "unavailable":
            raise ValueError("report quality repair unavailable: scorecard ownership unknown")
        # Reconcile once more after report-quality repair, then sanitize every
        # mutable rendered surface before the exact-artifact finalizer computes the
        # PDF, Markdown, HTML, canonical JSON, and detached-manifest digests. No
        # renderer or sanitizer may change retained bytes after that binding point.
        repaired = _phase2_review_truth_node(_reconcile(repaired))
        sanitized = _sanitize_published_artifacts(repaired)
        # Some compatibility extensions legitimately rebind global report helpers during
        # preparation/rendering. Reassert the terminal language producer and validator at
        # the exact last mutable boundary, immediately before client-report finalization.
        _reassert_terminal_report_language_authority()
        with report_delivery_phase_scope("artifact_finalize"):
            finalized = completion.finalize_client_report_package(sanitized)
        final_canonical = (
            finalized.get("json")
            if isinstance(finalized.get("json"), Mapping)
            else {}
        )
        if final_canonical:
            from nico.comprehensive_finding_roadmap_v1 import assert_final_roadmap_binding
            assert_final_roadmap_binding(final_canonical)
            # Finalization legitimately appends deterministic manifest/navigation
            # metadata. Bind the persisted truth hash only after that last mutation so
            # publication and read authority describe the same canonical object.
            finalized["canonical_truth_sha256"] = canonical_sha256(
                final_canonical
            )
        validate_rendered_generated_coverage(source_tables, finalized)
        return finalized
    finally:
        end_generated_coverage_render(coverage_scope)
        # Render-input cache entries retain the entire canonical tree and its localized
        # projection. Final-report execution is serialized, so those heavyweight objects
        # are attempt-scoped and can be released on both success and failure. The bounded
        # translation-string caches remain warm for later Spanish assessments.
        release_comprehensive_spanish_render_input_cache_v94()


def _restore_render_scanner_register(
    package: Mapping[str, Any],
    retained_register: Mapping[str, Any],
    compact_register: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Restore exact evidence before quality repair, reconciliation and binding.

    The single-pass presentation compiler must preserve all register metadata.
    A changed or missing compact register cannot be hidden by reattaching the
    retained evidence. Compact intermediates never reach final validation.
    """
    canonical = package.get("json")
    assessment = canonical.get("assessment") if isinstance(canonical, Mapping) else None
    actual = assessment.get(_SCANNER_REGISTER_FIELD) if isinstance(assessment, Mapping) else None
    expected = dict(compact_register or {})
    expected["findings"] = []
    if not isinstance(actual, Mapping) or canonical_sha256(actual) != canonical_sha256(expected):
        raise ValueError("render_scanner_register_metadata_changed")
    restored_assessment = dict(assessment)
    restored_assessment[_SCANNER_REGISTER_FIELD] = deepcopy(dict(retained_register))
    restored_canonical = dict(canonical)
    restored_canonical["assessment"] = restored_assessment
    result = dict(package)
    result["json"] = restored_canonical
    return result


__all__ = [
    "VERSION",
    "_SCANNER_COMMAND_REPAIR",
    "_SCANNER_EVIDENCE_CONTRACT",
    "_AUTOMATED_DRAFT_CROSS_FORMAT",
    "_AUTOMATED_DRAFT_QUALITY_COMPAT",
    "_CANONICAL_CLIENT_TRUTH",
    "_SPANISH_GENERATED_AT",
    "_SCORE_PRESENCE_TRUTH",
    "_TRUTH_DIAGNOSTICS",
    "_ZERO_INCOMPLETE_VALIDATION",
    "_DECISION_SUMMARY_TRUTH",
    "_MARKDOWN_IDENTITY",
    "_PDF_NAVIGATION_TITLES",
    "_RENDERED_PACKAGE_REUSE",
    "_INCOMPLETE_ANALYZER_SUMMARY",
    "_PLATFORM_PARITY_SUMMARY",
    "_PLACEHOLDER_SANITIZATION",
    "_REPORT_CLARITY",
    "_COMPACT_DESIGN_MARKER_GATE",
    "_PDF_CONTROL_CHARACTER_GUARD",
    "_HUMAN_REVIEW_PACKAGE_CLEANUP",
    "_HUMAN_REVIEW_PACKAGE_CLEANUP_COMPAT",
    "_HUMAN_REVIEW_WORKSHEET_TITLE_CONTRACT",
    "_EXECUTIVE_SUMMARY_SEMANTIC_TRUTH",
    "_phase2_review_truth_node",
    "_phase2_review_truth_text",
    "_prepare_client_artifact_package",
    "_populate_premium_stage_summaries",
    "_rewrite_phase2_review_truth_pdf",
    "build_localized_markdown_projection",
    "rebuild_client_artifacts",
]
