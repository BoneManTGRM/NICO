"""Check retained ordinary PDFs locally without displaying report text or authorizing delivery."""
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
import re
import subprocess
import sys

_MAX_PDF_BYTES = 32 * 1024 * 1024
_RUN = re.compile(r"\bcomprun_[0-9a-f]{32}\b")
_SCORE = re.compile(r"\b(100|[1-9][0-9]?|0)/100\b")
_FOOTER = re.compile(r"(?:Document page|Página del documento) [1-9][0-9]* (?:of|de) [1-9][0-9]*")
_FONT_FLAGS = re.compile(r"\b(yes|no)\s+(?:yes|no)\s+(?:yes|no)\s+[0-9]+\s+[0-9]+\s*$")
_LABELS = {
    "en": ("TECHNICAL MATURITY", "EVIDENCE-ADJUSTED"),
    "es-MX": ("MADUREZ TÉCNICA", "AJUSTE POR EVIDENCIA"),
}


def _pages(text):
    pages = text.split("\f")
    if len(pages) > 1 and not pages[-1].strip():
        pages.pop()
    return pages


def check_report(text, *, locale, commit, run_id, scores):
    """Report presentation faults, not independent analyzer or approval evidence."""
    pages = _pages(text)
    issues = []
    if len(pages) < 2:
        return ["missing_body"]
    expected = _LABELS[locale]
    heading_line = next((i for i, line in enumerate(pages[0].splitlines())
                         if all(label in " ".join(line.split()) for label in expected)), None)
    if heading_line is None:
        issues.append("cover_labels_missing_or_wrong_language")
    else:
        following = pages[0].splitlines()[heading_line + 1:]
        row = next((line for line in following if line.strip()), "")
        actual = [int(value) for value in _SCORE.findall(row)]
        if actual != list(scores):
            issues.append("cover_scores_differ_from_evidence")
    if not re.search(r"\b" + re.escape(commit) + r"\b", pages[0]):
        issues.append("cover_commit_does_not_match")
    # Locate the run in report identity/front matter, not an incidental mention
    # or previously run assessment embedded in appendices.
    identity = "\n".join(pages[1:5])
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
    parser.add_argument("--technical", type=int, choices=range(101), required=True)
    parser.add_argument("--adjusted", type=int, choices=range(101), required=True)
    args = parser.parse_args()
    if re.fullmatch(r"[0-9a-f]{40}", args.commit) is None or not _RUN.fullmatch(args.run_id):
        parser.error("expected exact 40-digit commit and comprehensive run ID")
    failures = False
    for locale, path in (("en", args.english), ("es-MX", args.spanish)):
        try:
            if not path.is_file() or path.stat().st_size > _MAX_PDF_BYTES:
                raise ValueError("invalid PDF input")
            with path.open("rb") as source:
                if source.read(5) != b"%PDF-":
                    raise ValueError("invalid PDF input")
            result = subprocess.run(
                ["pdftotext", "-layout", str(path.resolve()), "-"], check=True,
                capture_output=True, encoding="utf-8", timeout=30,
            )
        except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
            print(f"{locale}: PDF extraction unavailable", file=sys.stderr)
            return 2
        issues = check_report(result.stdout, locale=locale, commit=args.commit,
                              run_id=args.run_id, scores=(args.technical, args.adjusted))
        print(f"{locale}: " + (", ".join(issues) if issues else "presentation checks passed"))
        failures |= bool(issues)
        try:
            inventory = subprocess.run(
                ["pdffonts", "-f", "1", "-l", "1", str(path.resolve())], check=True,
                capture_output=True, encoding="utf-8", timeout=15,
            )
            warning = cover_font_warning(inventory.stdout)
        except (OSError, UnicodeError, subprocess.SubprocessError):
            warning = "cover font embedding not measured"
        if warning:
            print(f"{locale}: advisory: {warning}")
    return int(failures)


if __name__ == "__main__":
    sys.exit(main())
