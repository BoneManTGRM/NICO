"""Attach internal destinations to the rows actually drawn by the TOC renderers."""
from pypdf.generic import ArrayObject, FloatObject, NameObject, NullObject

_PREFIX = "NICO:generated-toc-row:"


def mark_printed_toc_row(pdf, *, y: float, font_size: float, target_page_number: int) -> None:
    """Place an invisible link covering one printed title and page number.

    A standalone TOC page cannot resolve final report page objects yet. Use
    its own page as the temporary local destination (never an external URI).
    The final assembler replaces it with the exact rendered row destination.
    """
    bookmark = f"nico-contents-placeholder-{pdf.getPageNumber()}"
    pdf.bookmarkPage(bookmark)
    pdf.linkRect(
        f"{_PREFIX}{target_page_number}", bookmark,
        (49, y - 2, 564, y + font_size + 2),
        relative=0, thickness=0,
    )


def bind_printed_toc_links(writer, *, toc_page_count: int, target_page_numbers) -> None:
    """Resolve every generated link against the assembled PDF's page sequence."""
    expected = list(target_page_numbers)
    generated = []
    # Only privately assembled, newly generated Contents pages are inspected.
    for index in range(1, toc_page_count + 1):
        page = writer.pages[index]
        for reference in page.get("/Annots") or ():
            annotation = reference.get_object()
            contents = str(annotation.get("/Contents") or "")
            if not contents.startswith(_PREFIX):
                continue
            marker = contents.removeprefix(_PREFIX)
            dest = annotation.get("/Dest")
            if (not marker.isascii() or not marker.isdecimal() or len(marker) > 9
                    or annotation.get("/Subtype") != "/Link" or "/A" in annotation
                    or not isinstance(dest, ArrayObject) or len(dest) != 2
                    or dest[0] != page.indirect_reference or dest[1] != "/Fit"):
                raise ValueError("invalid_generated_contents_link")
            generated.append((annotation, int(marker)))
    if [number for _, number in generated] != expected:
        raise ValueError("generated_contents_links_do_not_match_printed_rows")
    if any(not 1 <= number <= len(writer.pages) or 2 <= number <= toc_page_count + 1
           for number in expected):
        raise ValueError("generated_contents_link_target_out_of_range")

    # Validate the full row sequence before writing anything, and do not
    # retain the temporary marker in the artifact.
    for annotation, number in generated:
        target = writer.pages[number - 1]
        annotation[NameObject("/Dest")] = ArrayObject([
            target.indirect_reference, NameObject("/XYZ"),
            FloatObject(target.mediabox.left), FloatObject(target.mediabox.top), NullObject(),
        ])
        del annotation["/Contents"]
