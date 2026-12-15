"""Privately reserve and verify one composer-owned coverage page.

Page markers identify layout only. Numeric authority comes from the separately
verified canonical projection, and sealed-byte authority from existing receipts.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import re

from pypdf import PdfReader
from pypdf.generic import NameObject, TextStringObject

from nico.self_serve_candidate.sealed_readback import exact_pdf_bytes
from nico.source_table_export_binding import _encoded

_MARK = NameObject("/NicoGeneratedCoveragePage")
_TITLE = {"en": "Bounded profile coverage", "es-MX": "Cobertura del perfil acotado"}
_ES = {
    "Eligible-source coverage fraction": "Fracción de cobertura del código elegible",
    "Eligible-source analysis coverage (%)": "Cobertura de análisis del código elegible (%)",
    "Observed supported-source coverage fraction": "Fracción de cobertura del código compatible observado",
    "Whole supported-source coverage (%)": "Cobertura de todo el código de lenguajes admitidos (%)",
}
_FOOTER = {
    "en": re.compile(r"Document page [1-9][0-9]* of [1-9][0-9]*"),
    "es-MX": re.compile(r"Página del documento [1-9][0-9]* de [1-9][0-9]*"),
}


@dataclass(frozen=True)
class CoveragePageRequest:
    # Only minted by the existing trusted compiler and never hydrated from input.
    generated_export: object
    original_profile: dict
    locale: str


@dataclass(frozen=True)
class CoveragePageRange:
    locale: str
    projection_sha256: str
    first_page: int
    page_count: int
    artifact_sha256: str


def _page_plan(request):
    from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport
    from nico.report_source_coverage_display_v1 import source_coverage_fraction, source_coverage_percentage
    from nico.verified_complexity_view_v1 import COPY_ES, _digest

    if type(request) is not CoveragePageRequest or request.locale not in _TITLE:
        raise ValueError("generated_coverage_page_scope_invalid")
    projection = request.generated_export
    profile = request.original_profile
    if (type(projection) is not GeneratedCoverageExport or type(profile) is not dict
            or projection.payload()["binding"]["profile_sha256"] != _digest(profile)):
        raise ValueError("generated_coverage_page_projection_invalid")
    rows = (
        *projection.rows,
        ("Eligible-source coverage fraction", source_coverage_fraction(profile, "eligible_source_files")),
        ("Eligible-source analysis coverage (%)", source_coverage_percentage(
            profile, "eligible_source_files", "eligible_source_coverage_percent")),
    )
    if any(value == "Not verified" for _, value in rows):
        raise ValueError("generated_coverage_page_source_not_verified")
    locale = request.locale
    translations = {**COPY_ES, **_ES} if locale == "es-MX" else {}
    if locale == "es-MX" and any(label not in translations for label, _ in rows):
        raise ValueError("generated_coverage_page_language_unverified")
    displayed = tuple((translations.get(label, label), "No aplica" if locale == "es-MX"
                       and value == "Not applicable" else str(value)) for label, value in rows)
    digest = sha256(_encoded([projection.payload(), locale, displayed])).hexdigest()
    return digest, _TITLE[locale], displayed


def render_selected_coverage_page(request):
    """Make one bounded, native-text page, never a raw draft appendix."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas

    digest, title, rows = _page_plan(request)
    if len(rows) != 9:
        raise ValueError("generated_coverage_page_row_count_invalid")
    buffer = BytesIO()
    document = Canvas(buffer, pagesize=letter, invariant=1)
    document.setFont("Helvetica-Bold", 14)
    document.drawString(54, 734, title)
    document.setFont("Helvetica", 10)
    for i, (label, value) in enumerate(rows):
        if stringWidth(label, "Helvetica", 10) > 365 or stringWidth(value, "Helvetica", 10) > 90:
            raise ValueError("generated_coverage_page_layout_overflow")
        y = 700 - 24 * i
        document.drawString(54, y, label)
        document.drawRightString(558, y, value)
    document.showPage()
    document.save()
    return digest, buffer.getvalue()


def mark_selected_coverage_page(writer, source_page, *, projection_sha256):
    """Attach structural provenance only to the reserved compiler page."""
    writer.add_page(source_page)
    writer.pages[-1][_MARK] = TextStringObject(projection_sha256)


def _verify_page(page, request, digest, title, rows):
    if page.get(_MARK) != digest:
        raise ValueError("generated_coverage_page_marker_changed")
    lines = [" ".join(line.split()) for line in page.extract_text().splitlines() if line.strip()]
    # The only extra text allowed at the end of this page is the known footer.
    # Certificate prepending does not necessarily renumber the approved source.
    if lines and _FOOTER[request.locale].fullmatch(lines[-1]):
        lines.pop()
    expected = " ".join((title, *(part for row in rows for part in row)))
    if " ".join(lines) != expected:
        raise ValueError("generated_coverage_page_rows_differ_from_evidence")


def verify_retained_page(pages, request, final):
    """The grant owns the page number. Never search the document on readback."""
    digest, title, rows = _page_plan(request)
    if (final.projection_sha256 != digest or final.page_count != 1
            or not 3 <= final.first_page <= len(pages)):
        raise ValueError("generated_coverage_page_range_changed")
    _verify_page(pages[final.first_page - 1], request, digest, title, rows)


def _validated_range(pdf, request, *, expected_page=None, expected_count=None, require_final=False):
    """Discover the unique composer marker only when producing a new artifact."""
    digest, title, rows = _page_plan(request)
    if type(pdf) is not bytes or not 5 < len(pdf) <= 32 * 1024 * 1024 or not pdf.startswith(b"%PDF-"):
        raise ValueError("generated_coverage_page_pdf_invalid")
    reader = PdfReader(BytesIO(pdf), strict=True)
    if expected_count is not None and len(reader.pages) != expected_count:
        raise ValueError("generated_coverage_page_count_changed")
    marked = [i for i, page in enumerate(reader.pages, 1) if _MARK in page]
    if len(marked) != 1:
        raise ValueError("generated_coverage_page_owner_missing_or_duplicate")
    first = marked[0]
    if first < (3 if require_final else 2) or (expected_page is not None and first != expected_page):
        raise ValueError("generated_coverage_page_range_changed")
    _verify_page(reader.pages[first - 1], request, digest, title, rows)
    return CoveragePageRange(request.locale, digest, first, 1, sha256(pdf).hexdigest())


def verify_composed_coverage_page(pdf, request, *, first_page):
    return _validated_range(pdf, request, expected_page=first_page)


def verify_sealed_coverage_page(retained, *, seal, request, composed_range):
    """Rebind after authorized cover/TOC movement on exact sealed bytes only."""
    digest, _, _ = _page_plan(request)
    if (type(composed_range) is not CoveragePageRange or composed_range.page_count != 1
            or composed_range.locale != request.locale or composed_range.projection_sha256 != digest
            or type(composed_range.first_page) is not int or composed_range.first_page < 2
            or re.fullmatch(r"[0-9a-f]{64}", composed_range.artifact_sha256) is None):
        raise ValueError("generated_coverage_composer_binding_missing")
    pdf = exact_pdf_bytes(retained, binding=seal)
    return _validated_range(pdf, request, expected_page=composed_range.first_page + 1, require_final=True)
