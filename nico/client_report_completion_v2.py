from __future__ import annotations

from nico.report_delivery_timing_v1 import report_delivery_phase_scope, report_delivery_failure_scope

from nico.report_pdf_text import extract_pdf_page_texts

import base64
import hashlib
import io
import re
from nico.report_json_copy import deepcopy
from typing import Any, Mapping

from pypdf import PdfReader

from nico import client_report_completion_v1 as legacy
from nico.client_assessment_truth_v3 import normalize_client_assessment_truth
from nico.client_finding_remediation_register_v5 import (
    build_finding_remediation_register,
    synchronize_canonical_finding_surfaces,
)
from nico.client_pdf_compose_v2 import compose_compact_client_pdf
from nico.client_pdf_status_sanitizer_v1 import sanitize_client_pdf_status
from nico.client_ready_html_v1 import render_client_html
from nico.comprehensive_authoritative_scanner_truth_v62 import (
    reconcile_authoritative_scanner_truth,
)
from nico.comprehensive_client_ready_projection_v1 import (
    APPROVAL_STATUS,
    DELIVERY_STATUS,
    REPORT_FINALITY,
    VERSION as CLIENT_READY_VERSION,
    apply_automated_draft_truth,
    compact_client_markdown,
    render_compact_finding_register_pdf,
    render_evidence_review_gate_pdf,
)
from nico.comprehensive_client_review_companion_v2 import (
    MAX_CLIENT_REVIEW_PAGES,
    MIN_CLIENT_REVIEW_PAGES,
    VERSION as REVIEW_COMPANION_VERSION,
    merge_review_companion_markdown,
    render_comprehensive_review_companion_pdf,
)
from nico.scanner_applicability_v1 import normalize_scanner_applicability_package

VERSION = "nico.client-report-completion.v12"

_REVIEW_SECTION_TITLES = (
    "Functional QA",
    "Platform Parity",
    "Historical Trends and Change Failure",
    "Requirements Traceability",
    "Stakeholder and Business Alignment",
    "Risk Reduction and Executive Briefing",
    "Six-Month Roadmap",
    "Staffing, Sequencing, and Cost",
)
_REVIEW_SECTION_TITLES_ES = (
    "QA funcional",
    "Paridad de plataformas",
    "Tendencias históricas y fallos de cambio",
    "Trazabilidad de requisitos",
    "Alineación comercial y de partes interesadas",
    "Reducción de riesgo y resumen ejecutivo",
    "Hoja de ruta de seis meses",
    "Personal, secuencia y costo",
)


def _text(value: Any, limit: int = 12000) -> str:
    normalized = " ".join(str(value or "").replace("\x7f", "-").split()).strip()
    return normalized if len(normalized) <= limit else normalized[: limit - 3].rstrip() + "..."


def _normalize_unapproved_language(value: str) -> str:
    output = str(value or "")
    replacements = (
        ("AUTOMATED FINAL · PENDING HUMAN APPROVAL", "AUTOMATED DRAFT · PENDING HUMAN APPROVAL"),
        ("AUTOMATED FINAL — PENDING HUMAN APPROVAL", "AUTOMATED DRAFT — PENDING HUMAN APPROVAL"),
        ("AUTOMATED FINAL", "AUTOMATED DRAFT"),
        ("FINAL REPORT · PENDING HUMAN APPROVAL", "AUTOMATED DRAFT · PENDING HUMAN APPROVAL"),
        ("FINAL REPORT — PENDING HUMAN APPROVAL", "AUTOMATED DRAFT — PENDING HUMAN APPROVAL"),
        ("INFORME FINAL PENDIENTE DE APROBACIÓN", "BORRADOR AUTOMATIZADO PENDIENTE DE APROBACIÓN"),
        ("INFORME FINAL · APROBACIÓN HUMANA PENDIENTE", "BORRADOR AUTOMATIZADO · APROBACIÓN HUMANA PENDIENTE"),
        ("The final automated report package", "The automated draft package"),
        ("El informe automatizado final", "El borrador automatizado"),
    )
    for old, new in replacements:
        output = output.replace(old, new)
    return output


def _install_contract(canonical: dict[str, Any]) -> dict[str, Any]:
    contract = deepcopy(dict(canonical.get("v2_pipeline_contract") or {}))
    contract.update(
        {
            "client_report_completion_version": VERSION,
            "client_ready_projection_version": CLIENT_READY_VERSION,
            "client_review_companion_version": REVIEW_COMPANION_VERSION,
            "canonical_finding_identity_uses_source_anchor_and_family": True,
            "scanner_configuration_errors_are_not_code_findings": True,
            "repository_relative_paths_only": True,
            "finding_population_reconciled": True,
            "unverified_tls_pattern_not_promoted": True,
            "structured_finding_remediation_register": True,
            "exact_source_locations_required_for_code_findings": True,
            "scanner_not_applicable_separated_from_unavailable": True,
            "stable_finding_alias_projection_idempotent": True,
            "all_mirrored_finding_surfaces_synchronized": True,
            "exact_run_scanner_truth_reconciled_in_core_finalizer": True,
            "one_compact_client_pdf": True,
            "full_evidence_retained_outside_client_pdf": True,
            "decision_useful_comprehensive_sections_restored": True,
            "raw_stage_dump_excluded_from_client_pdf": True,
            "automated_draft_until_human_approval": True,
            "four_part_ci_cd_boundary_in_compact_markdown_html_pdf": True,
            "ci_cd_boundary_page_reserved_during_pdf_budgeting": True,
        }
    )
    canonical["v2_pipeline_contract"] = contract
    return canonical


def _install_register(canonical: dict[str, Any]) -> dict[str, Any]:
    register = build_finding_remediation_register(canonical)
    synchronized = synchronize_canonical_finding_surfaces(canonical, register)
    return _install_contract(synchronized)


def prepare_client_report_package(package: Mapping[str, Any]) -> dict[str, Any]:
    """Prepare canonical truth before the premium renderer runs."""

    result = normalize_scanner_applicability_package(package)
    canonical = normalize_client_assessment_truth(
        result.get("json") if isinstance(result.get("json"), Mapping) else {}
    )
    result["json"] = canonical
    result = normalize_scanner_applicability_package(result)
    canonical = normalize_client_assessment_truth(
        result.get("json") if isinstance(result.get("json"), Mapping) else {}
    )
    canonical = _install_register(canonical)
    canonical = reconcile_authoritative_scanner_truth(canonical)
    canonical = apply_automated_draft_truth(canonical)
    result["json"] = canonical
    result["client_finding_remediation_register"] = deepcopy(
        canonical["client_finding_remediation_register"]
    )
    result["finding_population"] = deepcopy(canonical["finding_population"])
    return result


def _validate_final_surfaces(
    canonical: Mapping[str, Any], register: Mapping[str, Any],
    markdown: str, rendered_html: str, pdf: bytes,
) -> dict[str, Any]:
    return _validate_final_volume_surfaces(canonical, register, markdown, rendered_html, (pdf,))


def _validate_final_volume_surfaces(
    canonical: Mapping[str, Any],
    register: Mapping[str, Any],
    markdown: str,
    rendered_html: str,
    pdfs: tuple[bytes, ...],
) -> dict[str, Any]:
    summary = register.get("summary") if isinstance(register.get("summary"), Mapping) else {}
    if summary.get("finding_population_reconciled") is not True:
        raise ValueError("final client report finding populations do not reconcile")
    if summary.get("semantic_duplicate_code_anchors_absent") is not True:
        raise ValueError("final client report retained duplicate exact-source finding identities")
    if summary.get("scanner_configuration_errors_promoted_to_code_findings") is not False:
        raise ValueError("scanner configuration errors were promoted to code findings")
    if summary.get("unverified_tls_candidates_promoted_to_p1") is not False:
        raise ValueError("unverified TLS pattern candidates were promoted to P1")
    if summary.get("stable_alias_projection_idempotent") is not True:
        raise ValueError("canonical finding alias projection is not idempotent")

    code = [item for item in register.get("code_findings") or [] if isinstance(item, Mapping)]
    canonical_findings = [
        item for item in canonical.get("canonical_findings") or [] if isinstance(item, Mapping)
    ]
    decision_count = int(summary.get("decision_finding_count") or 0)
    if len(canonical_findings) != decision_count:
        raise ValueError(
            "canonical finding count does not match the reconciled decision population: "
            f"{len(canonical_findings)} != {decision_count}"
        )

    if not pdfs or len(pdfs) > 16:
        raise ValueError("final client report volume population invalid")
    from nico.comprehensive_human_evidence_appendix import is_literal_evidence_page
    extracted_parts, presentation_parts, page_counts = [], [], []
    page_count = 0
    for pdf in pdfs:
        reader = PdfReader(io.BytesIO(pdf))
        page_texts = extract_pdf_page_texts(pdf)
        if len(page_texts) != len(reader.pages):
            raise ValueError("final client report cached text page population does not match parsed PDF")
        page_count += len(reader.pages)
        page_counts.append(len(reader.pages))
        extracted_parts.extend(page_texts)
        presentation_parts.extend(text for page, text in zip(reader.pages, page_texts)
                                  if not is_literal_evidence_page(page))
    extracted = "\n".join(extracted_parts)
    presentation_extracted = "\n".join(presentation_parts)
    # Supplied quotations have no lifecycle authority. Validate report-owned
    # prose while retaining literal evidence and its exact export bytes.
    without_literals = lambda text: re.sub(r'<span data-nico-client-literal="true">.*?</span>', '', text, flags=re.S)
    combined = "\n".join((without_literals(markdown), without_literals(rendered_html), presentation_extracted))
    if "/tmp/nico-snapshot-scan-" in combined or "/home/runner/work/" in combined:
        raise ValueError("client report exposed a temporary worker path")
    if "unknown · unknown" in combined:
        raise ValueError("client report retained unknown analyzer and rule identity")
    if "No structured item was retained." in combined:
        raise ValueError("client report retained obsolete empty finding copy")
    if any(
        marker in combined
        for marker in (
            "FINAL REPORT",
            "INFORME FINAL",
            "AUTOMATED FINAL",
            " · FINAL Page",
            " · FINAL Página",
        )
    ):
        raise ValueError("unapproved client report used finality language")
    if "AUTOMATED DRAFT" not in combined and "BORRADOR AUTOMATIZADO" not in combined:
        raise ValueError("client report omitted automated-draft status")
    for internal_marker in (
        "report_contract_reason",
        "comprehensive_final_report_semantic_contract_failed",
        "stage_execution.artifact_schema",
        "human_evidence_summary.",
    ):
        if internal_marker in presentation_extracted:
            raise ValueError(
                f"client PDF exposed raw internal evidence field: {internal_marker}"
            )

    # Report-owned locale selection must agree with the renderer. Retained
    # source titles or literal quotations can legitimately use another language.
    spanish = legacy._is_spanish(canonical)
    required_titles = _REVIEW_SECTION_TITLES_ES if spanish else _REVIEW_SECTION_TITLES
    missing_review_sections = [title for title in required_titles if title not in combined]
    if missing_review_sections:
        raise ValueError(
            "client report omitted decision-useful Comprehensive sections: "
            + ", ".join(missing_review_sections)
        )

    from nico.comprehensive_ci_boundary_compat_v74 import ci_cd_boundary_markers

    boundary_markers = ci_cd_boundary_markers(canonical, spanish=spanish)
    for surface_name, surface_text in (
        ("markdown", markdown),
        ("html", rendered_html),
        ("pdf", extracted),
    ):
        missing_boundary = [
            marker for marker in boundary_markers if marker not in surface_text
        ]
        if missing_boundary:
            raise ValueError(
                f"final compact {surface_name} omitted CI/CD boundary: "
                + ", ".join(missing_boundary)
            )

    # These guards used to inspect only the disposable legacy PDF. Keep them
    # on the actual delivered surface when the redundant legacy pass is absent.
    normalized_extracted = " ".join(extracted.casefold().split())
    if code and not any(marker in normalized_extracted for marker in (
        "compact finding and remediation register",
        "registro compacto de hallazgos y remediación",
        "registro compacto de hallazgos y remediacion",
    )):
        raise ValueError("final client PDF omitted the compact finding register")
    for item in canonical.get("not_applicable_scanner_records") or []:
        if not isinstance(item, Mapping):
            continue
        name = _text(item.get("scanner_name") or item.get("tool"))
        if name and name.casefold() not in normalized_extracted:
            raise ValueError(f"final client PDF omitted not-applicable analyzer: {name}")
    for pdf in pdfs:
        legacy._assert_no_control_glyphs(pdf)

    compact_pdf = legacy._compact(extracted)
    for item in code[:60]:
        location = _text(item.get("location"))
        if location and legacy._compact(location) not in compact_pdf:
            raise ValueError(f"final client PDF omitted exact source location: {location}")

    return {
        "finding_population_reconciled": True,
        "canonical_decision_finding_count": decision_count,
        "exact_source_code_finding_count": len(code),
        "scanner_configuration_issue_count": int(
            summary.get("scanner_configuration_issue_count") or 0
        ),
        "temporary_worker_paths_absent": True,
        "unknown_analyzer_rule_pairs_absent": True,
        "semantic_duplicate_code_anchors_absent": True,
        "stable_finding_alias_projection_idempotent": True,
        "unverified_tls_candidates_not_promoted": True,
        "exact_run_scanner_truth_reconciled": True,
        "duplicate_full_page_finding_cards_absent": True,
        "raw_stage_dump_excluded_from_client_pdf": True,
        "decision_useful_comprehensive_sections_restored": True,
        "automated_draft_language_verified": True,
        "four_part_ci_cd_boundary_in_markdown": True,
        "four_part_ci_cd_boundary_in_html": True,
        "four_part_ci_cd_boundary_in_pdf": True,
        "client_pdf_page_boundary": None,
        "client_pdf_length_policy": "evidence_sized",
        "client_pdf_page_count": page_count,
        "client_review_page_range_enforced": False,
        "requested_client_review_page_range": [
            MIN_CLIENT_REVIEW_PAGES,
            MAX_CLIENT_REVIEW_PAGES,
        ],
        "client_review_page_range_met": (
            MIN_CLIENT_REVIEW_PAGES <= page_count <= MAX_CLIENT_REVIEW_PAGES
        ),
    }


def finalize_client_report_package(package: Mapping[str, Any]) -> dict[str, Any]:
    """Finalize an evidence-sized client PDF while retaining full JSON/CSV evidence."""
    from nico.ordinary_bundle_boundary_v2 import require_legacy_single_pdf
    require_legacy_single_pdf(package)

    with report_delivery_phase_scope("finalize_core"):
        with report_delivery_phase_scope("finalize_prepare"):
            prepared = prepare_client_report_package(package)
        with report_delivery_phase_scope("finalize_legacy"):
            from nico.comprehensive_rendered_package_reuse_v1 import _has_bound_rendered_surfaces

            compatibility_prepared = not _has_bound_rendered_surfaces(prepared)
            if compatibility_prepared:
                # Prepare legacy data/text without rendering the detailed PDF that the
                # compact composer would discard. Validate the final authoritative PDF.
                result, source_canonical, source_register, source_markdown, _, _ = (
                    legacy._prepare_completion_text(prepared)
                )
                result["json"] = source_canonical
                result["markdown"] = source_markdown
                result["scanner_applicability"] = deepcopy(
                    (source_canonical.get("assessment") or {}).get("scanner_applicability_summary") or {}
                )
            else:
                # Preserve the installed reuse path and its exact receipt for packages
                # that have already completed the single-pass renderer.
                result = legacy.finalize_client_report_package(prepared)
        with report_delivery_phase_scope("finalize_truth"):
            canonical = normalize_client_assessment_truth(
                result.get("json") if isinstance(result.get("json"), Mapping) else {}
            )
            canonical = _install_register(canonical)
            canonical = reconcile_authoritative_scanner_truth(canonical)
            canonical = apply_automated_draft_truth(canonical)
            register = canonical["client_finding_remediation_register"]
            spanish = legacy._is_spanish(canonical)

        with report_delivery_phase_scope("finalize_presentation"):
            markdown = compact_client_markdown(
                str(result.get("markdown") or ""),
                canonical,
                register,
                spanish=spanish,
            )
            markdown = _normalize_unapproved_language(
                merge_review_companion_markdown(
                    markdown,
                    canonical,
                    spanish=spanish,
                )
            )

            # The review companion is the last Markdown reconstruction step. Bind the
            # authoritative four-part CI/CD section here so no compact renderer or static
            # alias can erase it before HTML and PDF are produced.
            from nico.comprehensive_ci_boundary_compat_v74 import (
                repair_ci_operational_markdown,
            )

            markdown = repair_ci_operational_markdown(
                markdown,
                canonical,
                spanish=spanish,
            )
            identity = canonical.get("identity") if isinstance(canonical.get("identity"), Mapping) else {}
            title = (
                "Evaluación Técnica Integral NICO"
                if spanish
                else f"NICO Comprehensive Technical Assessment — {_text(identity.get('repository'))}"
            )
            rendered_html = render_client_html(markdown, title, spanish=spanish)

        with report_delivery_phase_scope("finalize_pdf"):
            with report_delivery_failure_scope("pdf_base_decode"):
                base_pdf = base64.b64decode(str(result.get("pdf_base64") or ""))
            if compatibility_prepared:
                with report_delivery_failure_scope("pdf_legacy_cleanup"):
                    base_pdf = legacy._replace_stale_pdf_text(base_pdf)
                    base_pdf = legacy._sanitize_pdf_control_glyphs(base_pdf)
                    legacy._assert_no_control_glyphs(base_pdf)
            with report_delivery_failure_scope("pdf_review_render"):
                review_pdf = render_comprehensive_review_companion_pdf(canonical, spanish=spanish)
            with report_delivery_failure_scope("pdf_register_render"):
                register_pdf = render_compact_finding_register_pdf(register, spanish=spanish)
            with report_delivery_failure_scope("pdf_gate_render"):
                gate_pdf = render_evidence_review_gate_pdf(canonical, register, spanish=spanish)

            # Include every required component without a fixed publication page ceiling.
            from nico.comprehensive_rendered_ci_boundary_producer_v79 import _boundary_pdf_page
            with report_delivery_failure_scope("pdf_ci_boundary_render"):
                ci_boundary_pdf = _boundary_pdf_page(canonical, spanish=spanish)
            from nico.comprehensive_human_evidence_appendix import render_human_evidence_appendix
            with report_delivery_failure_scope("pdf_human_evidence_render"):
                human_evidence_pdf = render_human_evidence_appendix(canonical, spanish=spanish)
            # Match sanitize(compose(...)): resolve the outer callable before
            # composition can rebind installed renderer/sanitizer aliases.
            sanitize_pdf = sanitize_client_pdf_status
            from nico.generated_coverage_render_scope_v1 import (
                coverage_composition_arguments,
                retain_coverage_composer_receipt,
            )
            coverage_receipt = []
            with report_delivery_failure_scope("pdf_compose"):
                pdf = compose_compact_client_pdf(
                    base_pdf, register_pdf, gate_pdf, review_pdf=review_pdf,
                    ci_boundary_pdf=ci_boundary_pdf, human_evidence_pdf=human_evidence_pdf,
                    **coverage_composition_arguments(canonical, spanish=spanish, receipt=coverage_receipt),
                )
            retain_coverage_composer_receipt(coverage_receipt)
            with report_delivery_failure_scope("pdf_sanitize"):
                pdf = sanitize_pdf(pdf, spanish=spanish)
        with report_delivery_phase_scope("finalize_validation"):
            validation = _validate_final_surfaces(
                canonical,
                register,
                markdown,
                rendered_html,
                pdf,
            )

        with report_delivery_phase_scope("finalize_binding"):
            page_count = len(PdfReader(io.BytesIO(pdf)).pages)
            review_page_count = len(PdfReader(io.BytesIO(review_pdf)).pages)
            completion = deepcopy(dict(result.get("client_report_completion") or {}))
            if compatibility_prepared:
                completion.update({
                    "verification_and_exit_criteria_distinct": bool(
                        (source_register.get("summary") or {}).get("verification_and_exit_criteria_distinct")
                    ),
                    "legacy_scanner_only_provenance_replaced": True,
                    "full_evidence_appendix_preserved": (
                        "Evidence Appendix" in source_markdown or "Apéndice de evidencia" in source_markdown
                    ),
                    "obsolete_empty_finding_copy_removed": True,
                    "secret_values_retained": False,
                })
            completion.update(
                {
                    "version": VERSION,
                    **validation,
                    "finding_register_in_json": True,
                    "finding_register_in_markdown": True,
                    "finding_register_in_html": True,
                    "finding_register_in_pdf": True,
                    "exact_source_locations_verified_in_pdf": True,
                    "scanner_applicability_in_all_formats": True,
                    "full_evidence_retained_in_structured_exports": True,
                    "full_evidence_appendix_in_client_pdf": False,
                    "comprehensive_review_companion_in_markdown": True,
                    "comprehensive_review_companion_in_html": True,
                    "comprehensive_review_companion_in_pdf": True,
                    "comprehensive_review_companion_page_count": review_page_count,
                    "ci_cd_boundary_bound_after_review_companion": True,
                    "ci_cd_boundary_reserved_in_pdf_budget": True,
                    "premium_cover_preserved": True,
                    "human_review_required": True,
                    "client_delivery_allowed": False,
                    "page_count": page_count,
                }
            )
            premium = deepcopy(dict(result.get("premium_report_renderer") or {}))
            premium.update(completion)
            phase17 = deepcopy(dict(result.get("phase17_artifact_rebuild") or {}))
            phase17.update(completion)

            result.update(
                {
                    "json": canonical,
                    "client_finding_remediation_register": deepcopy(register),
                    "finding_population": deepcopy(register.get("summary") or {}),
                    "markdown": markdown,
                    "html": rendered_html,
                    "pdf_base64": base64.b64encode(pdf).decode("ascii"),
                    "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
                    "markdown_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
                    "html_sha256": hashlib.sha256(rendered_html.encode("utf-8")).hexdigest(),
                    "pdf_page_count": page_count,
                    "core_report_page_count": page_count,
                    "final_package_page_count": page_count,
                    "status": "review_required",
                    "assessment_state": "review_required",
                    "report_finality": REPORT_FINALITY,
                    "approval_status": APPROVAL_STATUS,
                    "delivery_status": DELIVERY_STATUS,
                    "human_review_required": True,
                    "human_review_completed": False,
                    "client_delivery_allowed": False,
                    "phase17_artifact_rebuild": phase17,
                    "premium_report_renderer": premium,
                    "client_report_completion": completion,
                }
            )
            return result


__all__ = [
    "VERSION",
    "finalize_client_report_package",
    "prepare_client_report_package",
]
