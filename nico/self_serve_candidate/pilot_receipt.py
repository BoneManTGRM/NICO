"""One-page private test receipts. No source report or findings are attached."""
from collections.abc import Mapping
from io import BytesIO

from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID

MARKER = "requester_pilot_fixture"
HEADINGS = {
    "en": "Private download test",
    "es-MX": "Prueba de descarga privada",
}
DISCLOSURES = {
    "en": "Synthetic test receipt. NICO did not assess this repository.",
    "es-MX": "Comprobante de prueba. NICO no evaluó este repositorio.",
}


def require_fixture_mode(record, canonical, *, pilot):
    """A partially marked record cannot cross the ordinary or private test boundary."""
    final = record.get("stage_results", {}).get(FINAL_REPORT_STAGE_ID, {})
    if not isinstance(final, Mapping) or not isinstance(canonical, Mapping):
        raise ValueError("requester_receipt_source_invalid")
    report_id = str(canonical.get("report_id") or "")
    if pilot:
        if (final.get(MARKER) is not True or canonical.get(MARKER) is not True
                or report_id != "requester-pilot-" + record["identity"]["run_id"]):
            raise ValueError("requester_pilot_fixture_required")
    elif MARKER in final or MARKER in canonical or report_id.startswith("requester-pilot-"):
        raise ValueError("requester_pilot_fixture_in_ordinary_issuer")


def render_receipt(*, locale, identity, source_digest):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas

    labels = (("Human reviewed", "Issuer", "Run", "Repository", "Commit", "Fixture PDF SHA-256")
              if locale == "en" else
              ("Revisión humana", "Emisor", "Ejecución", "Repositorio", "Revisión de código", "SHA-256 del PDF de prueba"))
    values = ("NO", "NICO", identity["run_id"], identity["repository"], identity["commit_sha"], source_digest)
    output = BytesIO()
    pdf = Canvas(output, pagesize=letter, invariant=True)
    pdf.setTitle(HEADINGS[locale])
    pdf.setAuthor("NICO")
    pdf.setFont("Helvetica-Bold", 21)
    pdf.drawString(48, 724, HEADINGS[locale])
    pdf.setFont("Helvetica", 12)
    pdf.drawString(48, 690, DISCLOSURES[locale])
    for index, (label, value) in enumerate(zip(labels, values, strict=True)):
        top = 638 - index * 62
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(48, top, label)
        width = stringWidth(value, "Helvetica", 11)
        pdf.setFont("Helvetica", 11 * min(1, 510 / max(1, width)))
        pdf.drawString(48, top - 17, value)
    pdf.showPage()
    pdf.save()
    return output.getvalue()
