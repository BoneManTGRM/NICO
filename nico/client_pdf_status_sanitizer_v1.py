from __future__ import annotations

from nico.report_pdf_text import extract_pdf_page_texts
from nico.report_delivery_timing_v1 import report_delivery_phase

import io
import re
import unicodedata
from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ByteStringObject, ContentStream, TextStringObject

VERSION = "nico.client-pdf-status-sanitizer.v6.4"

_EN_BOUNDARY = "AUTOMATED DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED"
_ES_BOUNDARY = "BORRADOR AUTOMATIZADO · APROBACIÓN HUMANA PENDIENTE · ENTREGA AL CLIENTE BLOQUEADA"
_REPLACEMENTS = (
    ("FINAL REPORT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED", _EN_BOUNDARY),
    ("FINAL REPORT — PENDING HUMAN APPROVAL — CLIENT DELIVERY BLOCKED", "AUTOMATED DRAFT — PENDING HUMAN APPROVAL — CLIENT DELIVERY BLOCKED"),
    ("FINAL REPORT PENDING HUMAN APPROVAL", "AUTOMATED DRAFT PENDING HUMAN APPROVAL"),
    ("AUTOMATED FINAL · PENDING HUMAN APPROVAL", "AUTOMATED DRAFT · PENDING HUMAN APPROVAL"),
    ("AUTOMATED FINAL — PENDING HUMAN APPROVAL", "AUTOMATED DRAFT — PENDING HUMAN APPROVAL"),
    ("AUTOMATED AUTOMATED DRAFT", "AUTOMATED DRAFT"),
    ("AUTOMATED FINAL", "AUTOMATED DRAFT"),
    ("INFORME FINAL · APROBACIÓN HUMANA PENDIENTE", "BORRADOR AUTOMATIZADO · APROBACIÓN HUMANA PENDIENTE"),
    ("INFORME FINAL PENDIENTE DE APROBACIÓN", "BORRADOR AUTOMATIZADO PENDIENTE DE APROBACIÓN"),
    (" · FINAL Page", " · AUTOMATED DRAFT Page"),
    (" · FINAL Página", " · BORRADOR AUTOMATIZADO Página"),
    (" · FINAL", " · AUTOMATED DRAFT"),
    ("a final automated assessment", "an automated draft assessment"),
    ("a final automated report", "an automated draft report"),
    ("final automated assessment", "automated draft assessment"),
    ("final automated report", "automated draft report"),
    ("a automated draft assessment", "an automated draft assessment"),
    ("a automated draft report", "an automated draft report"),
    (
        "not human approval or client-delivery authorization",
        "not client approval or delivery authorization",
    ),
    (
        "NICO completed an authorized Comprehensive Technical Assessment for ",
        "NICO generated an automated Comprehensive Technical Assessment draft for ",
    ),
    (
        "The package combines repository health, exact-location findings, architecture evidence, a six-month roadmap, and actionable remediation guidance for engineering and executive review.",
        "The evidence-bound package retains repository health, exact-location findings, architecture evidence, a roadmap framework, and structured exports for human review; it is not approval or client-delivery authorization.",
    ),
    (
        "No structured item was retained.",
        "No additional structured finding detail was retained for this section.",
    ),
)
_PRESERVED_CLIENT_MARKERS = (
    "comprehensive client review",
    "revision integral del cliente",
    "compact finding and remediation register",
    "complete exact-source index",
    "client evidence summary",
    "human review and acceptance gate",
    "registro compacto de hallazgos y remediacion",
    "indice completo de ubicaciones",
    "indice completo de fuentes exactas",
    "resumen de evidencia para revision",
    "resumen de evidencia del cliente",
    "puerta de revision humana y aceptacion",
    "puerta de revision y aceptacion humana",
)
_GENERIC_EVIDENCE_LABELS = ("retained evidence", "evidencia conservada")
_RAW_INTERNAL_MARKERS = (
    "stage_execution.",
    "artifact_schema",
    "human_evidence_",
    "human_evidence_summary.",
    "report_contract_reason",
    "comprehensive_final_report_semantic_contract_failed",
    "scanner_triage.",
    "technical_analysis.",
    "complexity_evidence.",
    "pre_render_scanner_truth.",
    "configuration_controls.",
    "roadmap[",
    "staffing_plan[",
    "scanner_execution_records[",
)

_SNAPSHOT_FIELD_PATH = re.compile(r"\bsnapshot\.(?=[a-z0-9_])")


def _normalized(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(value or ""))
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.casefold().split())


def _drop_internal_page(text: str) -> bool:
    normalized = _normalized(text)
    if any(marker in normalized for marker in _PRESERVED_CLIENT_MARKERS):
        return False
    # Keep the internal stage-only appendix out in both locales. Its
    # translated twin must not depend on English sentence punctuation.
    if any(
        all(marker in normalized for marker in markers)
        for markers in (
            (
                "immutable repository snapshot",
                "retained evidence",
                "stage id: immutable_repository_snapshot",
            ),
            (
                "instantanea inmutable del repositorio",
                "evidencia conservada",
                "id de etapa: immutable_repository_snapshot",
            ),
        )
    ):
        return True
    if "evidence appendix" in normalized or "apendice de evidencia" in normalized:
        return True
    if "report_contract_reason" in normalized or "comprehensive_final_report_semantic_contract_failed" in normalized:
        return True
    structural_count = sum(normalized.count(marker) for marker in _RAW_INTERNAL_MARKERS)
    # A sentence ending in “snapshot.” is prose, not a dotted evidence field.
    structural_count += len(_SNAPSHOT_FIELD_PATH.findall(normalized))
    # Legitimate client sections share these headings after sparse-page reflow.
    # Repetition alone cannot establish internal-page ownership. Keep the legacy
    # threshold when an internal field/path marker actually supplies that evidence.
    label_count = sum(normalized.count(label) for label in _GENERIC_EVIDENCE_LABELS)
    return structural_count > 0 and structural_count + label_count >= 2


def _replace_text(value: str) -> str:
    output = str(value or "")
    for old, new in _REPLACEMENTS:
        output = output.replace(old, new)
    return output


def _replace_operand(value: Any) -> tuple[Any, bool, str | None]:
    if isinstance(value, TextStringObject):
        original = str(value)
        replaced = _replace_text(original)
        return TextStringObject(replaced), replaced != original, replaced
    if isinstance(value, ByteStringObject):
        original = bytes(value)
        replaced = original
        for old, new in _REPLACEMENTS:
            replaced = replaced.replace(old.encode("utf-8"), new.encode("utf-8"))
            replaced = replaced.replace(old.encode("latin-1", "ignore"), new.encode("latin-1", "ignore"))
        decoded: str | None = None
        for encoding in ("utf-8", "latin-1"):
            try:
                decoded = replaced.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        return ByteStringObject(replaced), replaced != original, decoded
    return value, False, None


def _dedupe_boundary(value: Any, seen: set[str]) -> tuple[Any, bool]:
    replaced, changed, text = _replace_operand(value)
    if text in {_EN_BOUNDARY, _ES_BOUNDARY}:
        if text in seen:
            if isinstance(replaced, ByteStringObject):
                return ByteStringObject(b""), True
            return TextStringObject(""), True
        seen.add(text)
    return replaced, changed


@report_delivery_phase("client_pdf_status_sanitizer")
def sanitize_client_pdf_status(pdf: bytes, *, spanish: bool | None = None) -> bytes:
    if not pdf.startswith(b"%PDF"):
        raise ValueError("client PDF status sanitizer requires a valid PDF")
    reader = PdfReader(io.BytesIO(pdf))
    page_texts = extract_pdf_page_texts(pdf)
    if len(page_texts) != len(reader.pages):
        raise ValueError("client PDF status text population mismatch")
    writer = PdfWriter()
    from nico.comprehensive_human_evidence_appendix import is_literal_evidence_page
    for index, source_page in enumerate(reader.pages):
        page_text = page_texts[index]
        if is_literal_evidence_page(source_page):
            # This dedicated appendix is a literal source record. A supplier may
            # quote internal field names or lifecycle phrases without making the
            # page internal boilerplate or granting those phrases authority.
            writer.add_page(source_page)
            continue
        if _drop_internal_page(page_text):
            continue
        writer.add_page(source_page)
        page = writer.pages[-1]
        contents = page.get_contents()
        if contents is None:
            continue
        stream = ContentStream(contents, writer)
        changed = False
        seen_boundaries: set[str] = set()
        for operands, operator in stream.operations:
            if operator == b"Tj" and operands:
                operands[0], operand_changed = _dedupe_boundary(operands[0], seen_boundaries)
                changed = changed or operand_changed
            elif operator == b"TJ" and operands:
                for index, value in enumerate(operands[0]):
                    operands[0][index], operand_changed = _dedupe_boundary(value, seen_boundaries)
                    changed = changed or operand_changed
            elif operator in {b"'", b'"'} and operands:
                operands[-1], operand_changed = _dedupe_boundary(operands[-1], seen_boundaries)
                changed = changed or operand_changed
        if changed:
            page.replace_contents(stream)
    if not writer.pages:
        raise ValueError("client PDF sanitization removed every page")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


__all__ = ["VERSION", "sanitize_client_pdf_status"]
