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


def fixture_package(identity, created_at):
    """The source is a generated, inert workflow fixture, with no claims about repository contents."""
    from base64 import b64encode
    from hashlib import sha256
    from reportlab.pdfgen.canvas import Canvas
    from nico.candidate_phase1_workload_refinement_v1 import refine_candidate_review_workload
    from nico.client_finding_remediation_register_v5 import build_finding_remediation_register
    from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
    from nico.comprehensive_native_providers_v5 import build_canonical_scanner_finding_register

    language = identity["report_language"]
    title, note = (("Prueba sintética de NICO", "No se evaluó el repositorio.") if language == "es-MX"
                   else ("NICO synthetic workflow test", "No repository assessment was performed."))
    output = BytesIO()
    canvas = Canvas(output, invariant=1)
    canvas.setTitle(title)
    canvas.drawString(60, 720, title)
    canvas.drawString(60, 685, note)
    canvas.drawString(60, 650, identity["run_id"])
    canvas.save()
    pdf = output.getvalue()
    report_id = "requester-pilot-" + identity["run_id"]
    # Measure the fixture's explicit empty populations using the ordinary NICO
    # register builders. It has no scanner executions or repository findings.
    scanner = build_canonical_scanner_finding_register({"scanner_results": []}, identity["commit_sha"])
    document = {
        "requester_pilot_fixture": True, "identity": dict(identity), "report_id": report_id,
        "report_language": language, "generated_at": created_at.replace("+00:00", "Z"),
        "scanner_execution_records": [], "canonical_findings": [],
        "assessment": {"canonical_scanner_finding_register": refine_candidate_review_workload(scanner)},
        "stage_summaries": [
            {"stage_id": stage, "status": "not_executed", "summary": note, "requester_pilot_fixture": True}
            for stage in ("dependency_security_static_analysis", "risk_reduction_and_executive_briefing")
        ],
    }
    document["client_finding_remediation_register"] = build_finding_remediation_register(document)
    markdown = title + "\n\n" + note
    html = f'<h1>{title}</h1><p>{note}</p>'
    return {"report_id": report_id, "json": document, "canonical_truth_sha256": canonical_sha256(document),
            "approval_status": "pending_human_approval", "delivery_status": "blocked_pending_human_approval",
            "client_delivery_allowed": False,
            "markdown": markdown, "markdown_sha256": sha256(markdown.encode()).hexdigest(),
            "html": html, "html_sha256": sha256(html.encode()).hexdigest(),
            "pdf_base64": b64encode(pdf).decode("ascii"), "pdf_sha256": sha256(pdf).hexdigest()}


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
