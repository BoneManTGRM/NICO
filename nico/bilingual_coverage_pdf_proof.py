"""Read-only proof for snapshot coverage printed in both final requester PDFs.

This is a preflight check, not a delivery authorization or a sign-off.
"""
from collections.abc import Mapping
from hashlib import sha256
import re
from unicodedata import normalize

from nico.comprehensive_coverage_reconciliation_v1 import snapshot_path_accounting
from nico.comprehensive_report_package import _source_cell
from nico.report_pdf_text import extract_pdf_page_texts
from nico.report_source_coverage_display_v1 import source_sampling_partition

_LANGUAGES = {"en", "es-MX"}
_MAX_PDF_BYTES = 16 * 1024 * 1024


def _flat(text):
    return " ".join(normalize("NFC", text).split())


def _verify_bounded_sampling(pages, cell, sampling):
    # Restrict matches to the printed bounded-profile table, not the cover,
    # reconciliation table, or an unrelated evidence narrative.
    title = cell("Bounded profile coverage")
    stop = cell("Observed supported-source coverage fraction")
    text = " ".join(pages[1:])
    titles = list(re.finditer(r"(?<!\S)" + re.escape(title) + r"(?=\s|$)", text))
    if not titles:
        raise ValueError("coverage_pdf_bounded_profile_missing")
    expected = sampling if sampling is not None else ("Not verified", "Not verified")
    for index, heading in enumerate(titles):
        end = titles[index + 1].start() if index + 1 < len(titles) else len(text)
        body = text[heading.end():end]
        bound = re.search(r"(?<!\S)" + re.escape(stop) + r"(?=\s|$)", body)
        if bound is None:
            raise ValueError("coverage_pdf_bounded_profile_unextractable")
        body = body[:bound.start()]
        for label, next_label, value in zip(
            ("Sampled eligible source files", "Unsampled eligible source files"),
            ("Analyzed source files", "Unavailable profile files"), expected,
        ):
            row = r"(?<!\S)" + re.escape(cell(label)) + r"(?=\s|$)"
            matches = list(re.finditer(row, body))
            if len(matches) != 1:
                raise ValueError("coverage_pdf_sampling_row_not_unique")
            suffix = body[matches[0].end():].lstrip()
            observed = cell(value)
            # Require a complete cell. If a page split inserted text after the
            # row, accept only the explicitly expected adjacent row boundary.
            next_row = cell(next_label)
            if not re.match(re.escape(observed) + r"\s+" + re.escape(next_row) + r"(?=\s|$)", suffix):
                raise ValueError("coverage_pdf_printed_sampling_mismatch")


def verify_printed_coverage_pair(stages, identity, pdfs, sealed_hashes, *,
                                 allow_not_applicable=False, canonical_stages=None):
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
    profiles = [stage["profile_coverage"] for stage in canonical_stages or ()
                if isinstance(stage, Mapping) and isinstance(stage.get("profile_coverage"), Mapping)
                and stage["profile_coverage"]]
    if table is None and not allow_not_applicable:
        raise ValueError("coverage_pdf_snapshot_table_not_applicable")
    # Optional coverage never makes the final-byte seal optional. Authenticate
    # both editions even when no coverage facts apply to this assessment.
    has_coverage = table is not None or bool(profiles)
    sampling = source_sampling_partition(profiles) if has_coverage else None
    result = {}
    for locale in sorted(_LANGUAGES):
        content = pdfs[locale]
        if type(content) is not bytes or not 4 < len(content) <= _MAX_PDF_BYTES:
            raise ValueError("coverage_pdf_bytes_invalid")
        digest = sha256(content).hexdigest()
        if digest != sealed_hashes[locale]:
            raise ValueError("coverage_pdf_seal_mismatch")
        if not has_coverage:
            continue

        def cell(value):
            return _flat(_source_cell(value, spanish=locale == "es-MX"))

        pages = tuple(_flat(text) for text in extract_pdf_page_texts(content))
        if profiles:
            _verify_bounded_sampling(pages, cell, sampling)
        if table is None:
            continue
        # The compact table must be whole on one page for this proof. Never
        # stitch arbitrary body fragments from different tables or pages.
        title = cell(table["title"])
        heading = re.compile(r"(?<!\S)" + re.escape(title) + r"(?=\s|$)")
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
    if table is None:
        return None
    return {"schema": "nico.bilingual-printed-coverage-proof.v1", "run_id": identity["run_id"],
            "commit_sha": identity["commit_sha"], "editions": result,
            "coverage_verified": table["rows"] != [["Snapshot path reconciliation", "Not verified"]]}
