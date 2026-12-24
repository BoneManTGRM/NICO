"""Keep resource changes local to a writer-owned report page."""

from pypdf import PageObject
from pypdf.generic import ArrayObject, DictionaryObject, NameObject


def merge_report_overlay(page: PageObject, overlay: PageObject) -> None:
    # PdfWriter preserves shared resource references. merge_page mutates the
    # dictionaries it merges and sorts /ProcSet in place. Copy only those
    # containers, keeping the writer's references to the actual fonts and images.
    resources = DictionaryObject(page["/Resources"])
    incoming = overlay["/Resources"]
    for key in ("/Font", "/XObject", "/ExtGState", "/ColorSpace", "/Pattern",
                "/Shading", "/Properties"):
        if key in incoming and key in resources:
            resources[NameObject(key)] = DictionaryObject(resources[key])
    if "/ProcSet" in incoming and "/ProcSet" in resources:
        resources[NameObject("/ProcSet")] = ArrayObject(resources["/ProcSet"])
    page[NameObject("/Resources")] = resources
    page.merge_page(overlay)
    # The original reader-side merge emitted one content stream. The writer
    # emits an array. Preserve the exact concatenated drawing bytes.
    page.replace_contents(page.get_contents())
