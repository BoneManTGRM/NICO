"""Check retained ordinary PDFs locally without displaying report text or authorizing delivery."""
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys

_MAX_PDF_BYTES = 32 * 1024 * 1024
_RUN = re.compile(r"\bcomprun_[0-9a-f]{32}\b")
_NUMERIC_SCORE = r"(?:100|[1-9][0-9]?|0)/100"
_UNSCORED = {"en": "NOT SCORED", "es-MX": "SIN PUNTUACIÓN"}
_FOOTER = re.compile(r"(?:Document page|Página del documento) [1-9][0-9]* (?:of|de) [1-9][0-9]*")
_FONT_FLAGS = re.compile(r"\b(yes|no)\s+(?:yes|no)\s+(?:yes|no)\s+[0-9]+\s+[0-9]+\s*$")
_LABELS = {
    "en": ("TECHNICAL MATURITY", "EVIDENCE-ADJUSTED"),
    "es-MX": ("MADUREZ TÉCNICA", "AJUSTE POR EVIDENCIA"),
}


# Exact labels of the existing bounded source-coverage table in each edition.
_COVERAGE_LABELS = {
    "en": (
        ("Eligible-source coverage fraction", "Eligible-source analysis coverage (%)"),
        ("Observed supported-source coverage fraction", "Whole supported-source coverage (%)"),
    ),
    "es-MX": (
        ("Fracción de cobertura del código elegible", "Cobertura de análisis del código elegible (%)"),
        ("Fracción de cobertura del código compatible observado", "Cobertura de todo el código de lenguajes admitidos (%)"),
    ),
}

_MEASURED_LABELS = {
    "en": ("Production files analyzed", "Distinct files with verified complexity"),
    "es-MX": ("Archivos de producción analizados", "Archivos distintos con complejidad verificada"),
}


_FINAL_MARKERS = {
    "en": ("CLIENT DELIVERY AUTHORIZED", "Client Delivery Authorization Certificate",
           "Human reviewed", "Run", "Commit"),
    "es-MX": ("ENTREGA AL CLIENTE AUTORIZADA", "Certificado de autorización de entrega al cliente",
              "Revisión humana", "Ejecución", "Revisión de código"),
}


# Use only page chrome, where the renderer prints the complete status
# banner. The detailed report may discuss a draft or a blocked delivery.
_DRAFT_BANNER = re.compile(
    r"\b(?:(?:AUTOMATED )?DRAFT [·|] PENDING HUMAN APPROVAL [·|] CLIENT DELIVERY BLOCKED"
    r"|BORRADOR(?: AUTOMATIZADO)? [·|] APROBACIÓN HUMANA PENDIENTE [·|] ENTREGA AL CLIENTE BLOQUEADA)\b",
    re.IGNORECASE,
)


def _draft_banner_pages(pages, *, first_page=1):
    found = []
    for number, page in enumerate(pages, first_page):
        lines = [" ".join(line.split()) for line in page.splitlines() if line.strip()]
        chrome_bands = (' '.join(lines[:3]), ' '.join(lines[-4:]))
        if any(_DRAFT_BANNER.search(band) for band in chrome_bands):
            found.append(number)
    return tuple(found)


_FINAL_COVER = {
    "en": (
        "HUMAN REVIEW CLIENT DELIVERY", "No Authorized",
        ("AUTHORIZED FINAL", "AUTOMATED VERIFICATION RECORDED", "CLIENT DELIVERY AUTHORIZED"),
    ),
    "es-MX": (
        "REVISIÓN HUMANA ENTREGA AL CLIENTE", "No Autorizada",
        ("FINAL AUTORIZADO", "VERIFICACIÓN AUTOMATIZADA REGISTRADA", "ENTREGA AL CLIENTE AUTORIZADA"),
    ),
}


def _cover_scores(row, locale, *, final=False):
    """Read exactly two positioned cards; unknown is not a score of zero."""
    unknown = _UNSCORED[locale]
    cell = f"({_NUMERIC_SCORE}|{re.escape(unknown)})"
    suffix = (" " + re.escape(_FINAL_COVER[locale][1])) if final else r"(?: .*)?"
    found = re.fullmatch(cell + " " + cell + suffix, " ".join(row.split()))
    if found is None:
        return None
    return tuple(None if value == unknown else int(value.split("/")[0])
                 for value in found.groups())


def _expected_score(text):
    if text == "unscored":
        return None
    if re.fullmatch(r"100|[1-9][0-9]?|0", text):
        return int(text)
    raise ValueError("score must be 0 through 100 or unscored")


def _final_cover_status(cover, locale):
    """Recognize the known cards and read back their exact values and status line."""
    headings = " ".join((*_LABELS[locale], _FINAL_COVER[locale][0]))
    lines = [" ".join(line.split()) for line in cover.splitlines() if line.strip()]
    header_rows = [i for i, line in enumerate(lines) if line == headings]
    if len(header_rows) != 1 or header_rows[0] + 1 >= len(lines):
        return ["final_cover_status_layout_unrecognized"]
    banner = _FINAL_COVER[locale][2]
    row = lines[header_rows[0] + 1]
    issues = []
    scores = _cover_scores(row, locale, final=True)
    if scores is None or None in scores or scores[1] > scores[0]:
        issues.append("final_cover_status_card_values_not_verified")
    prefix, count = (("Scored technical controls:", "7 of 7") if locale == "en"
                     else ("Controles técnicos puntuados:", "7 de 7"))
    if [line for line in lines if line.startswith(prefix)] != [f"{prefix} {count}"]:
        issues.append("final_cover_seven_controls_not_verified")
    chrome = " ".join(lines[-6:])
    if not any(separator.join(banner) in chrome for separator in (" | ", " · ")):
        issues.append("final_cover_authorized_footer_not_verified")
    return issues


def _read_pdf(path):
    # Open once; hash and inspect exactly the same bytes, not separate reads.
    if not path.is_file():
        raise ValueError("invalid PDF input")
    with path.open("rb") as source:
        content = source.read(_MAX_PDF_BYTES + 1)
    if len(content) > _MAX_PDF_BYTES or not content.startswith(b"%PDF-"):
        raise ValueError("invalid PDF input")
    return content


def _has_expected_certificate(text, locale, run_id, commit):
    heading, certificate, human, run, revision = _FINAL_MARKERS[locale]
    flat = " ".join(text.split())
    if heading not in flat or certificate not in flat:
        return False
    return all(re.search(r"(?<!\S)" + re.escape(label + " " + value) + r"(?=\s|$)", flat)
               for label, value in ((human, "NO"), (run, run_id), (revision, commit)))


def _pages(text):
    pages = text.split("\f")
    if len(pages) > 1 and not pages[-1].strip():
        pages.pop()
    return pages


def _source_coverage_issues(pages, locale, counts, measured=None):
    """Match each rendered coverage row against explicitly supplied retained evidence."""
    analyzed, eligible, supported = counts
    lines = [" ".join(line.split()) for page in pages for line in page.splitlines()]
    empty = "No aplica" if locale == "es-MX" else "Not applicable"
    issues = []
    # The generated page retains the production profile for eligible coverage,
    # but its supported fraction uses the distinct verified union. Never infer
    # either numerator from the PDF being checked.
    if measured is not None:
        if (type(measured) is not int or not 0 < measured <= supported <= 20_000
                or not 0 <= analyzed <= measured):
            return ["source_coverage_invalid_measured_count"]
        production_label, measured_label = _MEASURED_LABELS[locale]
        for key, label, value in (("production", production_label, analyzed),
                                  ("measured", measured_label, measured)):
            if [line for line in lines if line.startswith(label + " ")] != [f"{label} {value}"]:
                issues.append(f"source_coverage_{key}_count_missing_or_mismatched")
    eligible_labels, supported_labels = _COVERAGE_LABELS[locale]
    for metric, numerator, denominator, (fraction_label, percent_label) in (
        ("eligible", analyzed, eligible, eligible_labels),
        ("supported", analyzed if measured is None else measured, supported, supported_labels),
    ):
        for kind, label in (("fraction", fraction_label), ("percent", percent_label)):
            prefix = label + " "
            values = [line[len(prefix):] for line in lines if line.startswith(prefix)]
            if not values:
                issues.append(f"source_coverage_{metric}_{kind}_missing")
                continue
            if not denominator:
                valid = all(value == empty for value in values)
            elif kind == "fraction":
                valid = all(value == f"{numerator} / {denominator}" for value in values)
            else:
                expected = round(100 * numerator / denominator, 2)
                valid = all(
                    re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", value) is not None
                    and float(value) == expected for value in values
                )
            if not valid:
                issues.append(f"source_coverage_{metric}_{kind}_differs_from_evidence")
    return issues


def check_report(text, *, locale, commit, run_id, scores, authorized_final=False,
                 coverage_counts=None, verified_complexity_files=None):
    """Report presentation faults, not independent analyzer or approval evidence."""
    pages = _pages(text)
    issues = []
    cover = int(authorized_final)
    if len(pages) < cover + 2:
        return ["missing_body"]
    if authorized_final and not _has_expected_certificate(pages[0], locale, run_id, commit):
        issues.append("authorization_certificate_missing_or_mismatched")
    if authorized_final:
        issues.extend(f"page_{number}_draft_status_in_authorized_pdf"
                      for number in _draft_banner_pages(pages[1:], first_page=2))
        issues.extend(_final_cover_status(pages[cover], locale))
    if coverage_counts is not None:
        issues.extend(_source_coverage_issues(pages[cover + 1:], locale, coverage_counts, verified_complexity_files))
    elif verified_complexity_files is not None:
        issues.append("source_coverage_counts_required")
    expected = _LABELS[locale]
    heading_line = next((i for i, line in enumerate(pages[cover].splitlines())
                         if all(label in " ".join(line.split()) for label in expected)), None)
    if heading_line is None:
        issues.append("cover_labels_missing_or_wrong_language")
    else:
        following = pages[cover].splitlines()[heading_line + 1:]
        row = next((line for line in following if line.strip()), "")
        actual = _cover_scores(row, locale, final=authorized_final)
        if actual != tuple(scores):
            issues.append("cover_scores_differ_from_evidence")
    if not re.search(r"\b" + re.escape(commit) + r"\b", pages[cover]):
        issues.append("cover_commit_does_not_match")
    # Locate the run in report identity/front matter, not an incidental mention
    # or previously run assessment embedded in appendices.
    identity = "\n".join(pages[cover + 1:cover + 5])
    if set(_RUN.findall(identity)) != {run_id}:
        issues.append("front_matter_run_does_not_match")

    bodies = defaultdict(list)
    for page_num, page in enumerate(pages, 1):
        lines = [" ".join(line.split()) for line in page.splitlines() if line.strip()]
        if lines and _FOOTER.fullmatch(lines[-1]):
            lines.pop()
        if not any(char.isalnum() for line in lines for char in line):
            issues.append(f"page_{page_num}_no_extractable_body")
        elif len(lines) >= 4 and len(" ".join(lines).split()) >= 20:
            bodies[tuple(lines)].append(page_num)
    for numbers in bodies.values():
        if len(numbers) > 1:
            issues.append("duplicate_page_text_" + "_".join(str(n) for n in numbers))
    return issues


def cover_font_warning(inventory):
    flags = [match.group(1) for line in inventory.splitlines()
             if (match := _FONT_FLAGS.search(line))]
    if not flags:
        return "cover font embedding not measured"
    if "no" in flags:
        return "cover contains non-embedded fonts; viewer substitution is possible"
    return None


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--english", type=Path, required=True)
    parser.add_argument("--spanish", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--technical", type=_expected_score, required=True, metavar="0..100|unscored")
    parser.add_argument("--adjusted", type=_expected_score, required=True, metavar="0..100|unscored")
    parser.add_argument("--authorized-final", action="store_true")
    parser.add_argument("--english-sha256", help="final SHA-256 from the authorized edition receipt")
    parser.add_argument("--spanish-sha256", help="final SHA-256 from the authorized edition receipt")
    parser.add_argument(
        "--source-coverage", nargs=3, type=int, metavar=("ANALYZED", "ELIGIBLE", "SUPPORTED"),
        help="original production count, eligible count and all supported files from the retained profile",
    )
    parser.add_argument(
        "--verified-complexity-files", type=int, metavar="MEASURED",
        help="distinct measured count from the same committed Ordinary coverage receipt for generated pages",
    )
    args = parser.parse_args()
    if re.fullmatch(r"[0-9a-f]{40}", args.commit) is None or not _RUN.fullmatch(args.run_id):
        parser.error("expected exact 40-digit commit and comprehensive run ID")
    seals = (args.english_sha256, args.spanish_sha256)
    if args.authorized_final:
        if args.technical is None or args.adjusted is None or args.adjusted > args.technical:
            parser.error("authorized final mode requires numeric scores with adjusted <= technical")
        if any(re.fullmatch(r"[0-9a-f]{64}", seal or "") is None for seal in seals) or seals[0] == seals[1]:
            parser.error("authorized final mode requires two distinct edition seals from the release receipt")
    elif any(seal is not None for seal in seals):
        parser.error("edition seals require --authorized-final")
    if args.source_coverage is not None:
        analyzed, eligible, supported = args.source_coverage
        if not args.authorized_final or not 0 <= analyzed <= eligible <= supported:
            parser.error("source coverage requires authorized final mode and 0 <= analyzed <= eligible <= supported")
    if args.verified_complexity_files is not None and args.source_coverage is None:
        parser.error("--verified-complexity-files requires --source-coverage")
    failures = False
    for locale, path, seal in (("en", args.english, seals[0]), ("es-MX", args.spanish, seals[1])):
        try:
            content = _read_pdf(path)
            if seal is not None and sha256(content).hexdigest() != seal:
                print(f"{locale}: final PDF does not match the authorized seal", file=sys.stderr)
                failures = True
                continue
            result = subprocess.run(
                ["pdftotext", "-layout", "-", "-"], input=content, check=True,
                capture_output=True, timeout=30,
            )
            layout = result.stdout.decode("utf-8")
        except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
            print(f"{locale}: PDF extraction unavailable", file=sys.stderr)
            return 2
        issues = check_report(layout, locale=locale, commit=args.commit,
                              run_id=args.run_id, scores=(args.technical, args.adjusted),
                              authorized_final=args.authorized_final,
                              coverage_counts=args.source_coverage,
                              verified_complexity_files=args.verified_complexity_files)
        print(f"{locale}: " + (", ".join(issues) if issues else "presentation checks passed"))
        failures |= bool(issues)
        try:
            cover_page = str(2 if args.authorized_final else 1)
            inventory = subprocess.run(
                ["pdffonts", "-f", cover_page, "-l", cover_page, "-"], input=content,
                check=True, capture_output=True, timeout=15,
            )
            warning = cover_font_warning(inventory.stdout.decode("utf-8"))
        except (OSError, UnicodeError, subprocess.SubprocessError):
            warning = "cover font embedding not measured"
        if warning:
            print(f"{locale}: advisory: {warning}")
    return int(failures)


if __name__ == "__main__":
    sys.exit(main())
