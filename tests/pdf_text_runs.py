"""Read individually painted labels, without assuming a PDF reader's cell separator."""


def pdf_text_runs(page) -> list[str]:
    # pypdf 7 joins horizontally aligned cells in extract_text(). A visitor
    # retains their drawing order and boundaries, including wrapped lines.
    runs = []

    def collect(text, cm, tm, font, size):
        runs.extend(line.strip() for line in text.splitlines() if line.strip())

    page.extract_text(visitor_text=collect)
    return runs
