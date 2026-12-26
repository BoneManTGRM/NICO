from __future__ import annotations

import io
from functools import wraps
from collections.abc import Mapping
from typing import Any, Iterator

VERSION = "nico.comprehensive-platform-parity-summary.v1.2"
_PDF_MARKER = "_nico_platform_parity_pdf_v1"
_EN_EXCLUDED = "Runtime platform parity explicitly excluded; excluded inputs provide no assessment coverage or approval."
_ES_EXCLUDED = "Paridad de plataforma en ejecución excluida explícitamente; los insumos excluidos no aportan cobertura de evaluación ni aprobación."
_EN_REPOSITORY_ONLY = (
    "Repository indicator review complete; runtime platform parity not assessed."
)
_ES_REPOSITORY_ONLY = (
    "Revisión de indicadores del repositorio completa; "
    "paridad de plataforma en ejecución no evaluada."
)
_EN_NOT_ASSESSED = (
    "Repository indicator review not established; runtime platform parity not assessed; "
    "specialist acceptance not established."
)
_ES_NOT_ASSESSED = (
    "Revisión de indicadores del repositorio no establecida; "
    "paridad de plataforma en ejecución no evaluada; aceptación especializada no establecida."
)


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _normalized(value: Any) -> str:
    return _text(value).casefold().replace("_", "-")


def _iter_platform_records(value: Any) -> Iterator[Mapping[str, Any]]:
    kind = type(value)
    if (kind is str or kind is int or kind is float
            or kind is bool or kind is type(None)):
        return
    if isinstance(value, Mapping):
        identity = _normalized(
            value.get("stage_id")
            or value.get("section_id")
            or value.get("id")
            or value.get("label")
            or value.get("name")
            or value.get("title")
        )
        if "platform" in identity and "parity" in identity:
            yield value
        for key, item in value.items():
            key_text = _normalized(key)
            if "platform" in key_text and "parity" in key_text:
                if isinstance(item, Mapping):
                    yield item
                else:
                    yield {"status": item}
            yield from _iter_platform_records(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _iter_platform_records(item)


def canonical_platform_parity_status(canonical: Mapping[str, Any]) -> str:
    """Return conservative client wording without implying runtime parity review."""

    records = list(_iter_platform_records(canonical))
    for record in records:
        dimensions = record.get("assessment_dimensions")
        if isinstance(dimensions, Mapping) and dimensions.get("substantive_coverage") == "excluded":
            return "excluded"
    identity = canonical.get("identity") or {}
    for record in records:
        evidence = record.get("evidence")
        if not isinstance(evidence, Mapping):
            evidence = record
        source = evidence.get("source_indicator_identity") or {}
        paths = evidence.get("source_indicator_paths")
        if (isinstance(paths, list) and paths
                and all(isinstance(path, str) and path.strip() for path in paths)
                and evidence.get("source_indicator_state") == "retained_observation"
                and all(identity.get(key) and source.get(key) == identity[key]
                        for key in ("repository", "commit_sha", "run_id"))):
            return "complete_repository_only"
    return "not_assessed"


def canonical_platform_parity_line(
    canonical: Mapping[str, Any],
    *,
    spanish: bool,
) -> str:
    status = canonical_platform_parity_status(canonical)
    if status == "excluded":
        return _ES_EXCLUDED if spanish else _EN_EXCLUDED
    if status == "complete_repository_only":
        return _ES_REPOSITORY_ONLY if spanish else _EN_REPOSITORY_ONLY
    return _ES_NOT_ASSESSED if spanish else _EN_NOT_ASSESSED


def overlay_platform_parity_summary(
    pdf: bytes,
    canonical: Mapping[str, Any],
    *,
    spanish: bool,
) -> bytes:
    """Add one bounded platform-evidence line without changing page count."""

    if not pdf.startswith(b"%PDF"):
        raise ValueError("platform-parity summary requires a valid PDF")

    from pypdf import PdfReader, PdfWriter
    from nico.pdf_overlay import merge_report_overlay
    from reportlab.lib import colors
    from reportlab.pdfgen import canvas

    reader = PdfReader(io.BytesIO(pdf))
    if not reader.pages:
        raise ValueError("platform-parity summary requires at least one PDF page")

    line = canonical_platform_parity_line(canonical, spanish=spanish)
    existing = "\n".join(page.extract_text() or "" for page in reader.pages)
    if line.casefold() in existing.casefold():
        return pdf

    first = reader.pages[0]
    width = float(first.mediabox.width)
    height = float(first.mediabox.height)
    overlay_buffer = io.BytesIO()
    overlay = canvas.Canvas(
        overlay_buffer,
        pagesize=(width, height),
        invariant=1,
    )
    overlay.setFillColor(colors.white)
    overlay.rect(38, 38, max(1.0, width - 76), 18, stroke=0, fill=1)
    overlay.setFillColor(colors.HexColor("#475569"))
    overlay.setFont("Helvetica", 6.4)
    overlay.drawString(42, 44, line)
    overlay.save()

    overlay_page = PdfReader(io.BytesIO(overlay_buffer.getvalue())).pages[0]

    writer = PdfWriter()
    merge_report_overlay(writer.add_page(first), overlay_page)
    for page in reader.pages[1:]:
        writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    rendered = output.getvalue()
    rendered_reader = PdfReader(io.BytesIO(rendered))
    if len(rendered_reader.pages) != len(reader.pages):
        raise ValueError("platform-parity summary changed the client PDF page count")
    extracted = "\n".join(page.extract_text() or "" for page in rendered_reader.pages)
    if line.casefold() not in extracted.casefold():
        raise ValueError("bounded platform-parity summary was not retained in PDF")
    if "platform parity: complete" in extracted.casefold():
        raise ValueError("platform-parity summary retained prohibited completion language")
    return rendered


def install_comprehensive_platform_parity_summary() -> dict[str, Any]:
    """Bind one evidence-summary renderer across projection and completion aliases."""

    from nico import client_report_completion_v2 as completion
    from nico import comprehensive_client_ready_projection_v1 as projection

    current_pdf = projection.render_evidence_review_gate_pdf
    if not getattr(current_pdf, _PDF_MARKER, False):

        @wraps(current_pdf)
        def pdf_wrapped(
            canonical: Mapping[str, Any],
            register: Mapping[str, Any],
            *,
            spanish: bool,
        ) -> bytes:
            rendered = current_pdf(canonical, register, spanish=spanish)
            return overlay_platform_parity_summary(
                rendered,
                canonical,
                spanish=spanish,
            )

        setattr(pdf_wrapped, _PDF_MARKER, True)
        setattr(pdf_wrapped, "_nico_previous", current_pdf)
        projection.render_evidence_review_gate_pdf = pdf_wrapped

    completion.render_evidence_review_gate_pdf = (
        projection.render_evidence_review_gate_pdf
    )
    return {
        "status": "installed",
        "version": VERSION,
        "pdf_bound": getattr(
            projection.render_evidence_review_gate_pdf,
            _PDF_MARKER,
            False,
        ),
        "completion_pdf_alias_bound": (
            completion.render_evidence_review_gate_pdf
            is projection.render_evidence_review_gate_pdf
        ),
        "repository_indicator_review_can_be_complete": True,
        "runtime_platform_parity_assessed": False,
        "device_feature_permission_localization_parity_validated": False,
        "prohibited_platform_complete_claim_absent": True,
        "page_count_unchanged": True,
        "report_layout_unchanged": True,
        "human_review_required": True,
        "client_delivery_allowed": False,
    }


__all__ = [
    "VERSION",
    "canonical_platform_parity_line",
    "canonical_platform_parity_status",
    "install_comprehensive_platform_parity_summary",
    "overlay_platform_parity_summary",
]
