"""Generated Contents links point to the exact printed edition, not approximate text."""
from __future__ import annotations

import base64
import hashlib
import io
import re

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject
from reportlab.pdfgen import canvas

from nico import comprehensive_manifest_navigation_v1 as nav
from nico.comprehensive_authorized_report_v1 import build_authorized_report_pdf
from nico.comprehensive_printed_toc_links_v1 import bind_printed_toc_links, mark_printed_toc_row
from nico.comprehensive_spanish_presentation_parity_v1 import _renumber_spanish
from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
from tests.test_v2_premium_report_renderer import _package
from tests.pdf_text_runs import pdf_text_runs


def pdf_bytes(writer):
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def title(locale, index):
    return f"{'Sección de prueba' if locale == 'es-MX' else 'Synthetic section'} {index:03}"


def many_page_source(locale, count):
    out = io.BytesIO()
    doc = canvas.Canvas(out, invariant=1)
    doc.drawString(50, 760, "NICO")
    doc.showPage()
    for index in range(1, count + 1):
        doc.drawString(50, 760, title(locale, index))
        doc.showPage()
    doc.save()
    return out.getvalue()


def flattened_destinations(reader, nested):
    for destination in nested:
        if isinstance(destination, list):
            yield from flattened_destinations(reader, destination)
        else:
            yield destination.title, reader.get_destination_page_number(destination)


def assert_contents(reader, *, first_contents, toc_pages, physical_offset=0, check_outline=True):
    ref_indices = {page.indirect_reference.idnum: i for i, page in enumerate(reader.pages)}
    before = dict(flattened_destinations(reader, reader.outline))
    count = 0
    for i in range(first_contents, first_contents + toc_pages):
        page = reader.pages[i]
        lines = pdf_text_runs(page)
        # The four-phase overlay contains its own numbered rows below Contents.
        end = next(i for i, text in enumerate(lines) if text.startswith("NICO |"))
        lines = lines[:end]
        target_rows = [(lines[j - 1], int(line) - 1 + physical_offset)
                       for j, line in enumerate(lines) if j and re.fullmatch(r"[0-9]+", line)]
        annotations = [ref.get_object() for ref in page.get("/Annots", [])]
        assert len(annotations) == len(target_rows)
        last_y = None
        for (row, target_index), annot in zip(target_rows, annotations):
            assert annot.get("/Subtype") == "/Link"
            assert annot.get("/A") is None and "/Contents" not in annot
            destination = annot["/Dest"]
            assert destination[1] == "/XYZ" and len(destination) == 5
            assert ref_indices[destination[0].idnum] == target_index
            assert 0 <= target_index < len(reader.pages)
            if check_outline:
                assert target_index in before.values()
            assert tuple(annot["/Border"]) == (0, 0, 0)
            lower_x, lower_y, top_x, top_y = (float(x) for x in annot["/Rect"])
            assert 0 < lower_x < top_x < float(page.mediabox.width)
            assert 0 < lower_y < top_y < float(page.mediabox.height)
            if last_y is not None:
                assert top_y < last_y
            last_y = lower_y
            count += 1
    return count


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_both_contents_pages_link_every_printed_row(locale, monkeypatch):
    # Wire-only test injects unique synthetic headings; real semantic title
    # filtering is covered by the full final renderer test below.
    monkeypatch.setattr(nav, "_outline_title", lambda text: text.strip())
    row_count = 43
    original = many_page_source(locale, row_count)
    rendered = (_renumber_spanish(nav, original) if locale == "es-MX"
                else nav._renumber_and_outline(original))
    reader = PdfReader(io.BytesIO(rendered))
    toc_pages = (row_count + nav._TOC_ROWS_PER_PAGE - 1) // nav._TOC_ROWS_PER_PAGE
    assert toc_pages == 2
    assert len(reader.pages) == 1 + toc_pages + row_count
    assert assert_contents(reader, first_contents=1, toc_pages=toc_pages) == row_count
    titles = dict(flattened_destinations(reader, reader.outline))
    assert len(titles) == row_count + 1
    for index in range(1, row_count + 1):
        destination = index + toc_pages
        assert titles[title(locale, index)] == destination
        assert title(locale, index) in reader.pages[destination].extract_text()


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_full_final_renderer_and_certificate_page_shift_preserve_links(locale):
    package = rebuild_client_artifacts(_package(locale))
    src = base64.b64decode(package["pdf_base64"])
    reader = PdfReader(io.BytesIO(src))
    n = assert_contents(reader, first_contents=1, toc_pages=1)
    assert n > 0
    assert package["pdf_sha256"] == hashlib.sha256(src).hexdigest()
    authorized = build_authorized_report_pdf(
        src, identity=package["json"]["identity"],
        delivery_authorization={"authorized_at": "2026-11-28T00:30:00Z"},
        source_pdf_sha256=hashlib.sha256(src).hexdigest(),
        authorization_mode="automated", report_language=locale,
    )
    result = PdfReader(io.BytesIO(authorized))
    assert len(result.pages) == len(reader.pages) + 1
    assert assert_contents(result, first_contents=2, toc_pages=1, physical_offset=1) == n
    assert [(title, index + 1) for title, index in flattened_destinations(reader, reader.outline)] == list(
        flattened_destinations(result, result.outline)
    )
    human = build_authorized_report_pdf(
        src, identity=package["json"]["identity"],
        delivery_authorization={"authorized_at": "2026-11-28T00:30:00Z"},
        source_pdf_sha256=hashlib.sha256(src).hexdigest(),
        authorization_mode="human", report_language=locale,
    )
    # This existing human transformer does not import outlines, but newly
    # linked printed rows must survive its distinct page-by-page assembly.
    assert assert_contents(PdfReader(io.BytesIO(human)), first_contents=2,
                           toc_pages=1, physical_offset=1, check_outline=False) == n


def test_binder_rejects_mismatched_missing_excess_and_nonreport_targets():
    def source(printed_page=3):
        buffer = io.BytesIO()
        page = canvas.Canvas(buffer, invariant=1)
        mark_printed_toc_row(page, y=690, font_size=8.2, target_page_number=printed_page)
        page.showPage()
        page.save()
        writer = PdfWriter()
        writer.add_blank_page(612, 792)
        writer.add_page(PdfReader(io.BytesIO(buffer.getvalue())).pages[0])
        writer.add_blank_page(612, 792)
        return writer

    for printed, expected, reason in [
        (3, [4], "do_not_match"), (3, [], "do_not_match"),
        (3, [3, 3], "do_not_match"), (2, [2], "out_of_range"),
        (4, [4], "out_of_range"),
    ]:
        writer = source(printed)
        with pytest.raises(ValueError, match=reason):
            bind_printed_toc_links(writer, toc_page_count=1, target_page_numbers=expected)
        annotation = writer.pages[1]["/Annots"][0].get_object()
        assert annotation["/Dest"][0] == writer.pages[1].indirect_reference
        assert annotation["/Contents"].endswith(str(printed))

    writer = source()
    annotation = writer.pages[1]["/Annots"][0].get_object()
    annotation[NameObject("/A")] = TextStringObject("not a true internal link")
    with pytest.raises(ValueError, match="invalid_generated_contents_link"):
        bind_printed_toc_links(writer, toc_page_count=1, target_page_numbers=[3])
