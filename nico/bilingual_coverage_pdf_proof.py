"""Read-only proof for snapshot coverage printed in both final requester PDFs.

This is a preflight check, not a delivery authorization or a sign-off.
"""
from hashlib import sha256
import re
from unicodedata import normalize

from nico.comprehensive_coverage_reconciliation_v1 import snapshot_path_accounting
from nico.comprehensive_report_package import _source_cell
from nico.report_pdf_text import extract_pdf_page_texts

_LANGUAGES = {"en", "es-MX"}
_MAX_PDF_BYTES = 16 * 1024 * 1024


def _flat(text):
    return " ".join(normalize("NFC", text).split())


def verify_printed_coverage_pair(stages, identity, pdfs, sealed_hashes, *, allow_not_applicable=False):
    """Compare actual text with same-assessment counts; return exact-byte proof.

    Fail closed on ambiguous or unextractable layout. If acquisition cannot
    verify counts, require the explicit availability row in both editions.
    Return None only if the caller permits a genuinely non-applicable table.
    """
    if set(pdfs) != _LANGUAGES or set(sealed_hashes) != _LANGUAGES:
        raise ValueError("coverage_pdf_pair_required")
    if sealed_hashes["en"] == sealed_hashes["es-MX"]:
        raise ValueError("coverage_pdf_pair_not_distinct")
    table = snapshot_path_accounting(stages, identity)
    if table is None:
        if allow_not_applicable:
            return None
        raise ValueError("coverage_pdf_snapshot_table_not_applicable")
    result = {}
    for locale in sorted(_LANGUAGES):
        content = pdfs[locale]
        if type(content) is not bytes or not 4 < len(content) <= _MAX_PDF_BYTES:
            raise ValueError("coverage_pdf_bytes_invalid")
        digest = sha256(content).hexdigest()
        if digest != sealed_hashes[locale]:
            raise ValueError("coverage_pdf_seal_mismatch")

        def cell(value):
            return _flat(_source_cell(value, spanish=locale == "es-MX"))

        # The compact table must be whole on one page for this proof. Never
        # stitch arbitrary body fragments from different tables or pages.
        title = cell(table["title"])
        heading = re.compile(r"(?<!\S)" + re.escape(title) + r"(?=\s|$)")
        pages = tuple(_flat(text) for text in extract_pdf_page_texts(content))
        hits = [(number, page, match.end()) for number, page in enumerate(pages[1:], start=2)
                for match in heading.finditer(page)]
        if len(hits) != 1:
            raise ValueError("coverage_pdf_table_not_unique")
        number, page, offset = hits[0]
        cells = [cell(value) for value in table["columns"]]
        cells.extend(cell(value) for row in table["rows"] for value in row)
        pattern = re.compile(r"^\s+" + r"\s+".join(map(re.escape, cells)) + r"(?=\s|$)")
        match = pattern.match(page[offset:])
        if match is None:
            raise ValueError("coverage_pdf_printed_facts_mismatch")
        tail = page[offset + match.end():]
        if any(re.match(r"^\s+" + re.escape(cell(label)) + r"(?=\s|$)", tail)
               for label, _ in table["rows"]):
            raise ValueError("coverage_pdf_duplicate_fact")
        result[locale] = {"sha256": digest, "page": number}
    return {"schema": "nico.bilingual-printed-coverage-proof.v1", "run_id": identity["run_id"],
            "commit_sha": identity["commit_sha"], "editions": result,
            "coverage_verified": table["rows"] != [["Snapshot path reconciliation", "Not verified"]]}
