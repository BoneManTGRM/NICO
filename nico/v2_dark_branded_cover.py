from __future__ import annotations

import base64
import hashlib
import io
from copy import deepcopy
from typing import Any, Mapping

from nico.comprehensive_client_ready_projection_v1 import (
    EN_BOUNDARY,
    ES_BOUNDARY,
    clean_finding_title,
)
from nico.self_serve_candidate.run_identity import is_requester_run_id

VERSION = "nico.v2.dark-branded-cover.v3.4"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _score_pair(assessment: Mapping[str, Any], *, spanish: bool = False) -> tuple[str, str]:
    maturity = assessment.get("maturity_signal") if isinstance(assessment.get("maturity_signal"), Mapping) else {}
    technical = assessment.get("technical_score", maturity.get("technical_score", maturity.get("presented_score", maturity.get("score"))))
    adjusted = assessment.get("canonical_evidence_adjusted_score", assessment.get("evidence_adjusted_score", maturity.get("evidence_adjusted_score", technical)))
    unscored = "SIN PUNTUACIÓN" if spanish else "NOT SCORED"
    technical_label = f"{int(round(technical))}/100" if isinstance(technical, (int, float)) and not isinstance(technical, bool) else unscored
    adjusted_label = f"{int(round(adjusted))}/100" if isinstance(adjusted, (int, float)) and not isinstance(adjusted, bool) else unscored
    return technical_label, adjusted_label


def _priority_titles(canonical: Mapping[str, Any], *, spanish: bool = False) -> list[str]:
    findings = [item for item in canonical.get("canonical_findings") or [] if isinstance(item, Mapping)]
    titles: list[str] = []
    for item in findings:
        title = clean_finding_title(item.get("decision_title") or item.get("title"))
        if spanish and title.startswith("Reduce complexity in "):
            title = "Reducir la complejidad en " + title[len("Reduce complexity in "):]
        if title and title.casefold() not in {value.casefold() for value in titles}:
            titles.append(title)
        if len(titles) == 3:
            break
    if titles:
        return titles
    return [
        "No se conservaron hallazgos prioritarios sin resolver"
        if spanish
        else "No unresolved priority finding retained"
    ]


def _executive_posture(canonical: Mapping[str, Any], technical: str, adjusted: str, *, spanish: bool) -> str:
    identity = canonical.get("identity") if isinstance(canonical.get("identity"), Mapping) else {}
    repository = _text(identity.get("repository"))
    if spanish:
        return (
            f"NICO generó un borrador automatizado de Evaluación Técnica Integral para {repository}. "
            f"La madurez técnica ponderada es {technical} y la puntuación técnica ajustada por evidencia es {adjusted}. Esta señal ponderada de controles evaluados del repositorio no establece preparación operativa, cobertura exhaustiva, revisión profesional independiente ni seguridad de despliegue. "
            "El paquete basado en evidencia conserva la salud del repositorio, hallazgos con ubicación exacta, evidencia de arquitectura, "
            "un marco de hoja de ruta y exportaciones estructuradas para revisión humana; no constituye aprobación ni autorización de entrega."
        )
    return (
        f"NICO generated an automated Comprehensive Technical Assessment draft for {repository}. "
        f"Weighted technical maturity is {technical}; the evidence-adjusted technical score is {adjusted}. This weighted signal of assessed repository controls does not establish operational readiness, exhaustive coverage, independent professional review, or deployment safety. "
        "The evidence-bound package retains repository health, exact-location findings, architecture evidence, "
        "a roadmap framework, and structured exports for human review; it is not approval or client-delivery authorization."
    )


def _scored_control_count(assessment: Mapping[str, Any]) -> tuple[int, int] | None:
    sections = assessment.get("sections")
    if not isinstance(sections, list) or not sections:
        return None
    ids: set[str] = set()
    scored = 0
    for section in sections:
        if not isinstance(section, Mapping):
            return None
        control = section.get("id")
        if not isinstance(control, str) or not control.strip() or control in ids:
            return None
        ids.add(control)
        value = section.get("presented_score", section.get("score"))
        if value is None:
            continue
        if type(value) not in (int, float) or not 0 <= value <= 100:
            return None
        scored += 1
    return scored, len(ids)


def _fit_line(value: str, font: str, size: float, width: float) -> str:
    """Abbreviate a display-only field using the same metrics used to draw it."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    if stringWidth(value, font, size) <= width:
        return value
    marker = "..."
    if stringWidth(marker, font, size) > width:
        return ""
    lo, hi = 0, len(value)
    while lo < hi:
        middle = (lo + hi + 1) // 2
        if stringWidth(value[:middle] + marker, font, size) <= width:
            lo = middle
        else:
            hi = middle - 1
    return value[:lo].rstrip() + marker


def _cover(canonical: Mapping[str, Any], *, spanish: bool) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    identity = canonical.get("identity") if isinstance(canonical.get("identity"), Mapping) else {}
    assessment = canonical.get("assessment") if isinstance(canonical.get("assessment"), Mapping) else {}
    technical, adjusted = _score_pair(assessment, spanish=spanish)
    priorities = _priority_titles(canonical, spanish=spanish)
    width, height = letter
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)

    navy = colors.HexColor("#030817")
    panel = colors.HexColor("#0b1b34")
    border = colors.HexColor("#173f65")
    cyan = colors.HexColor("#38c7f2")
    teal = colors.HexColor("#35d5bf")
    muted = colors.HexColor("#9fb3ca")
    white = colors.white

    pdf.setFillColor(navy)
    pdf.rect(0, 0, width, height, fill=1, stroke=0)
    pdf.setFillColor(cyan)
    pdf.rect(0, height - 8, width * 0.73, 8, fill=1, stroke=0)
    pdf.setFillColor(teal)
    pdf.rect(width * 0.73, height - 8, width * 0.27, 8, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#0b2942"))
    pdf.circle(width + 12, height - 35, 165, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#0a3b4b"))
    pdf.circle(5, -30, 125, fill=1, stroke=0)

    left = 42
    pdf.setFillColor(cyan)
    pdf.setFont("Helvetica-Bold", 7.5)
    pdf.drawString(
        left,
        height - 42,
        "NICO / INTELIGENCIA DE INGENIERÍA BASADA EN EVIDENCIA"
        if spanish
        else "NICO / EVIDENCE-BOUND ENGINEERING INTELLIGENCE",
    )
    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 25)
    pdf.drawString(left, height - 88, "NICO COMPREHENSIVE")
    pdf.setFillColor(muted)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(
        left,
        height - 108,
        "Paquete de revisión técnica basado en evidencia"
        if spanish
        else "Evidence-Bound Technical Review Package",
    )

    labels = [
        ("TECHNICAL MATURITY" if not spanish else "MADUREZ TÉCNICA", technical, cyan),
        ("EVIDENCE-ADJUSTED" if not spanish else "AJUSTE POR EVIDENCIA", adjusted, teal),
        ("HUMAN REVIEW" if not spanish else "REVISIÓN HUMANA", "Pending" if not spanish else "Pendiente", colors.HexColor("#f5a623")),
        ("CLIENT DELIVERY" if not spanish else "ENTREGA AL CLIENTE", "Blocked" if not spanish else "Bloqueada", colors.HexColor("#d95df5")),
    ]
    gap = 9
    card_w = (width - 84 - gap * 3) / 4
    y = height - 182
    for index, (label, value, accent) in enumerate(labels):
        x = left + index * (card_w + gap)
        pdf.setFillColor(panel)
        pdf.setStrokeColor(border)
        pdf.roundRect(x, y, card_w, 58, 8, fill=1, stroke=1)
        pdf.setFillColor(accent)
        pdf.setFont("Helvetica-Bold", 6.2)
        pdf.drawString(x + 10, y + 39, label)
        pdf.setFillColor(white)
        value_size = min(15, (card_w - 20) * 15 / stringWidth(value, "Helvetica-Bold", 15))
        pdf.setFont("Helvetica-Bold", value_size)
        pdf.drawString(x + 10, y + 15, value)

    y_repo = height - 255
    pdf.setFillColor(panel)
    pdf.setStrokeColor(border)
    pdf.roundRect(left, y_repo, width - 84, 60, 9, fill=1, stroke=1)
    pdf.setFillColor(cyan)
    pdf.setFont("Helvetica-Bold", 6.5)
    pdf.drawString(left + 13, y_repo + 40, "ASSESSED REPOSITORY" if not spanish else "REPOSITORIO EVALUADO")
    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(left + 13, y_repo + 22, _fit_line(_text(identity.get("repository")), "Helvetica-Bold", 11, width - 110))
    pdf.setFillColor(muted)
    pdf.setFont("Helvetica", 6.2)
    pdf.drawString(left + 13, y_repo + 9, _text(identity.get("commit_sha")))
    pdf.drawRightString(width - 55, y_repo + 9, _text(canonical.get("generated_at") or identity.get("generated_at")))

    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(left, height - 285, "Postura ejecutiva" if spanish else "Executive posture")
    assurance = canonical.get("source_security_assurance")
    if is_requester_run_id(identity.get("run_id")):
        from nico.comprehensive_score_assurance_ledger_v45 import source_security_assurance

        # Private activation separately derives this paragraph from retained stages.
        assurance = source_security_assurance(canonical)
    if assurance:
        from nico.comprehensive_score_assurance_ledger_v45 import assurance_headline

        posture = assurance_headline({"source_security_assurance": assurance}, spanish=spanish)
    else:
        posture = _executive_posture(canonical, technical, adjusted, spanish=spanish)
    has_assurance = bool(assurance)
    posture_size = 9.5 if has_assurance else 7.1
    posture_leading = 13 if has_assurance else 10
    pdf.setFillColor(white if has_assurance else muted)
    pdf.setFont("Helvetica", posture_size)
    words = posture.split()
    lines: list[str] = []
    line = ""
    max_width = width - 84
    for word in words:
        candidate = f"{line} {word}".strip()
        if stringWidth(candidate, "Helvetica", posture_size) <= max_width:
            line = candidate
        else:
            if line:
                lines.append(line)
            line = _fit_line(word, "Helvetica", posture_size, max_width)
    if line:
        lines.append(line)
    for i, value in enumerate(lines[:8 if has_assurance else 5]):
        pdf.drawString(left, height - 303 - i * posture_leading, value)

    box_y = 155
    pdf.setFillColor(panel)
    pdf.setStrokeColor(border)
    pdf.roundRect(left, box_y, width - 84, 132, 10, fill=1, stroke=1)
    pdf.setFillColor(cyan)
    pdf.setFont("Helvetica-Bold", 6.5)
    pdf.drawString(left + 14, box_y + 111, "ELEMENTOS PRIORITARIOS PARA REVISIÓN" if spanish else "PRIORITY REVIEW ITEMS")
    for index, title in enumerate(priorities[:3], start=1):
        cy = box_y + 82 - (index - 1) * 28
        pdf.setFillColor(teal)
        pdf.circle(left + 18, cy + 3, 7, fill=1, stroke=0)
        pdf.setFillColor(navy)
        pdf.setFont("Helvetica-Bold", 7)
        pdf.drawCentredString(left + 18, cy + 1, str(index))
        pdf.setFillColor(white)
        pdf.setFont("Helvetica", 8)
        pdf.drawString(left + 34, cy, _fit_line(title, "Helvetica", 8, width - 84 - 34 - 13))

    scope_count = _scored_control_count(assessment)
    if scope_count is not None:
        scored, total = scope_count
        pdf.setFillColor(muted)
        pdf.setFont("Helvetica-Bold", 8.2)
        pdf.drawString(
            left, 100,
            f"Controles técnicos puntuados: {scored} de {total}" if spanish
            else f"Scored technical controls: {scored} of {total}",
        )

    boundary = ES_BOUNDARY if spanish else EN_BOUNDARY
    pdf.setFillColor(colors.HexColor("#f0a23a"))
    pdf.setFont("Helvetica-Bold", 6.4)
    pdf.drawString(left, 75, boundary[:115])
    pdf.setFillColor(muted)
    pdf.setFont("Helvetica", 6.2)
    pdf.drawString(
        left,
        60,
        "SOLO LECTURA · INSTANTÁNEA INMUTABLE · REVISIÓN HUMANA REQUERIDA"
        if spanish
        else "READ-ONLY · IMMUTABLE SNAPSHOT · HUMAN REVIEW REQUIRED",
    )
    pdf.setFillColor(cyan)
    pdf.setFont("Helvetica-Bold", 6.2)
    pdf.drawRightString(
        width - left,
        60,
        "IMPULSADO POR REPARODYNAMICS" if spanish else "POWERED BY REPARODYNAMICS",
    )
    pdf.setFillColor(colors.HexColor("#f0a23a"))
    pdf.setFont("Helvetica", 6.2)
    pdf.drawString(
        left,
        45,
        "La entrega al cliente permanece bloqueada hasta la aprobación humana autorizada explícita"
        if spanish
        else "Client delivery remains blocked until explicit authorized human approval",
    )
    pdf.setFillColor(muted)
    pdf.drawRightString(width - left, 45, "Página 1" if spanish else "Page 1")

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _existing_cover_page(text: str) -> bool:
    normalized = _text(text).casefold()
    if not normalized:
        return False
    explicit = (
        "decision-grade technical assessment",
        "evidence-bound technical review package",
        "paquete de revisión técnica basado en evidencia",
        "canonical score summary",
        "resumen canónico de puntuación",
        "completed an authorized comprehensive technical assessment",
        "completó una evaluación técnica integral autorizada",
    )
    if any(marker in normalized for marker in explicit):
        return True
    return (
        "nico comprehensive" in normalized
        and ("executive posture" in normalized or "postura ejecutiva" in normalized)
        and ("client delivery" in normalized or "entrega al cliente" in normalized)
    )


def apply_dark_branded_cover(package: Mapping[str, Any]) -> dict[str, Any]:
    from pypdf import PdfReader, PdfWriter

    result = deepcopy(dict(package))
    canonical = result.get("json") if isinstance(result.get("json"), Mapping) else {}
    identity = canonical.get("identity") if isinstance(canonical.get("identity"), Mapping) else {}
    language = _text(
        canonical.get("report_language")
        or canonical.get("locale")
        or identity.get("report_language")
        or identity.get("locale")
    ).casefold()
    spanish = language.startswith("es")
    original = base64.b64decode(str(result.get("pdf_base64") or ""))
    if not original.startswith(b"%PDF"):
        raise ValueError("dark branded cover requires a valid PDF")
    old_reader = PdfReader(io.BytesIO(original))
    cover_reader = PdfReader(io.BytesIO(_cover(canonical, spanish=spanish)))
    writer = PdfWriter()
    writer.add_page(cover_reader.pages[0])
    removed_cover_pages = 0
    for page in old_reader.pages:
        if _existing_cover_page(page.extract_text() or ""):
            removed_cover_pages += 1
            continue
        writer.add_page(page)
    if len(writer.pages) < 2:
        raise ValueError("dark branded cover replacement removed the complete report body")
    output = io.BytesIO()
    writer.write(output)
    pdf = output.getvalue()
    contract = deepcopy(dict(result.get("premium_report_renderer") or {}))
    contract.update({
        "dark_branded_cover_restored": True,
        "dark_cover_version": VERSION,
        "golden_cover_layout_restored": True,
        "canonical_score_sheet_removed": True,
        "duplicate_cover_pages_removed": removed_cover_pages,
        "single_cover_enforced": True,
        "localized_cover_language": "es-MX" if spanish else "en",
        "cross_language_cover_layout_parity": True,
        "automated_draft_boundary_visible": True,
        "authorized_automation_claims_absent": True,
        "decision_grade_claim_absent": True,
    })
    page_count = len(writer.pages)
    result.update({
        "pdf_base64": base64.b64encode(pdf).decode("ascii"),
        "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
        "pdf_page_count": page_count,
        "core_report_page_count": page_count,
        "final_package_page_count": page_count,
        "premium_report_renderer": contract,
    })
    return result


__all__ = ["VERSION", "apply_dark_branded_cover"]
