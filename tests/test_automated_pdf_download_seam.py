"""Offline proof of exact native-language PDF reuse, not an eligibility or route test."""
from __future__ import annotations

import base64
import hashlib
import io
import zipfile
from copy import deepcopy

import pytest
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from nico import comprehensive_automated_delivery_v1 as delivery
from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
from nico.comprehensive_review_decision_v1 import review_artifact_identity
from nico.comprehensive_same_run_locale_report_v1 import build_same_run_locale_pdf_response


TIMESTAMP = "2026-08-21T16:00:00Z"
LABELS = {"en": ("Technical evidence", "Measured results"),
          "es-MX": ("Evidencia técnica", "Resultados medidos")}


def _fixture(locale, *, measured=None):
    identity = {"run_id": "comprun_synthetic_native", "repository": "Example/Fixture",
                "commit_sha": "a" * 40, "evidence_ledger_id": "ledger_synthetic_native",
                "report_language": locale}
    canonical = {"report_id": "synthetic_native", "identity": identity, "assessment": {}}
    if measured is not None:
        canonical = measured
        identity = canonical["identity"]
    buffer = io.BytesIO()
    composer = canvas.Canvas(buffer, invariant=1)
    for index, title in enumerate(LABELS[locale]):
        composer.setPageSize((595 + index * 20, 842 - index * 32))
        composer.rect(25, 30, 200, 20)
        composer.bookmarkPage(f"fixture-{index}")
        composer.addOutlineEntry(title, f"fixture-{index}", level=index)
        if index == 0:
            composer.linkRect("", "fixture-1", (25, 30, 225, 50))
            if measured is not None:
                _draw_score_summary(composer, canonical, locale)
        composer.drawString(37, 600, title)
        composer.showPage()
    composer.save()
    pdf = buffer.getvalue()
    if measured is not None:
        pdf = _append_evidence(pdf, canonical, locale)
    source = {"report_id": canonical["report_id"], "json": canonical,
              "canonical_truth_sha256": canonical_sha256(canonical),
              "pdf_base64": base64.b64encode(pdf).decode(),
              "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
              "markdown": "# Synthetic report", "html": "<p>Synthetic report</p>"}
    record = {"identity": identity, "status": "review_required", "terminal": True,
              "revision": 7, "human_review_completed": False,
              "client_delivery_allowed": False, "reports": source}
    status = {**identity, "record": record, "reports": source, "terminal": True}
    return record, status


def _draw_score_summary(composer, canonical, locale):
    # The navigation probe uses lifecycle-neutral text. The native cases below
    # exercise the actual branded draft and its intentional banner rewrites.
    from nico.report_score_explanation import report_score_population
    from nico.v2_dark_branded_cover import _score_pair

    assessment = canonical["assessment"]
    scored, total = report_score_population(assessment, canonical["identity"])
    spanish = locale == "es-MX"
    technical, adjusted = _score_pair(assessment, spanish=spanish)
    lines = (("MADUREZ TÉCNICA", technical, "AJUSTE POR EVIDENCIA", adjusted,
              f"Controles técnicos puntuados: {scored} de {total}") if spanish else
             ("TECHNICAL MATURITY", technical, "EVIDENCE-ADJUSTED", adjusted,
              f"Scored technical controls: {scored} of {total}"))
    for index, line in enumerate(lines):
        composer.drawString(37, 550 - 20 * index, line)


def _append_evidence(pdf, canonical, locale):
    from pypdf import PdfWriter
    from reportlab.platypus import SimpleDocTemplate
    from nico.comprehensive_report_package import _source_pdf_tables
    from nico.v2_localized_report_quality_repairs import _spanish_scorecard_page
    from nico.v2_report_quality_repairs import _scorecard_page

    spanish = locale == "es-MX"
    writer = PdfWriter(clone_from=io.BytesIO(pdf))
    scorecard = (_spanish_scorecard_page if spanish else _scorecard_page)(canonical)
    writer.append(io.BytesIO(scorecard))
    evidence = io.BytesIO()
    document = SimpleDocTemplate(evidence, invariant=1)
    document.build(_source_pdf_tables(canonical["stage_summaries"][0], spanish=spanish,
                                      width=document.width - 12))
    writer.append(io.BytesIO(evidence.getvalue()))
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _scored_fixture(locale, monkeypatch, tmp_path, *, navigation=False):
    from nico.comprehensive_review_decision_v1 import report_package_from_record
    from tests.offline_seven_controls_fixture import scored_review_record

    def navigation_draft(canonical):
        return _fixture(locale, measured=canonical)[1]["reports"]

    record = scored_review_record(monkeypatch, tmp_path, language=locale, automated=True,
                                  navigation_draft=navigation_draft if navigation else None)
    return record, {**record["identity"], "record": record,
                    "reports": report_package_from_record(record), "terminal": True}


def _prepare_render_fixture(record, **kwargs):
    import sys
    from nico.comprehensive_review_decision_v1 import _report_package_view
    from nico.final_score_delivery_v1 import require_final_seven_controls

    assert record["identity"]["run_id"] == "comprun_synthetic_native"
    canonical = _report_package_view(record)["json"]
    assert canonical["report_id"] == "synthetic_native"
    # Observe entry without replacing the admission function or its result.
    calls = []
    previous = sys.getprofile()

    def observe(frame, event, arg):
        if event == "call" and frame.f_code is require_final_seven_controls.__code__:
            calls.append((frame.f_locals["record"] is record, frame.f_locals["canonical"] is canonical))

    try:
        sys.setprofile(observe)
        return delivery._prepare_automated_delivery_pdf(record, **kwargs)
    finally:
        sys.setprofile(previous)
        assert calls == [(True, True)]


@pytest.mark.parametrize("locale", ["en", "es-MX"])
@pytest.mark.parametrize("native_requester", [False, True])
def test_unscored_pdf_stays_private_before_sealing(locale, native_requester, monkeypatch):
    record, status = _fixture(locale)
    assert "stage_results" not in record
    pending = build_same_run_locale_pdf_response(status, locale)
    assert pending.headers["x-nico-client-delivery-allowed"] == "false"
    monkeypatch.setattr(delivery, "build_authorized_report_pdf",
                        lambda *_a, **_kw: pytest.fail("unscored source reached renderer"))
    with pytest.raises(ValueError, match="^ordinary_final_seven_controls_required$"):
        _prepare_render_fixture(
            record, expected_artifact_identity=review_artifact_identity(record),
            authorized_at=TIMESTAMP, native_requester=native_requester,
        )


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_one_exact_pdf_for_authorized_zip_and_direct_response_candidate(locale, monkeypatch, tmp_path):
    record, status = _scored_fixture(locale, monkeypatch, tmp_path, navigation=True)
    original = deepcopy(record)
    identity = review_artifact_identity(record)
    pending = build_same_run_locale_pdf_response(status, locale)
    assert pending.headers["x-nico-report-language"] == locale
    assert pending.headers["x-nico-approval-status"] == "pending_human_approval"
    assert pending.headers["x-nico-client-delivery-allowed"] == "false"
    prepared = _prepare_render_fixture(
        record, expected_artifact_identity=identity, authorized_at=TIMESTAMP,
    )
    archive = delivery.build_automated_delivery_package(
        record, expected_artifact_identity=identity, authorized_at=TIMESTAMP,
    )
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(archive["zip_base64"]))) as bundle:
        retained_bytes = bundle.read("01_nico_comprehensive_report.pdf")
    assert retained_bytes == prepared.pdf_bytes
    row = next(row for row in archive["manifest"]["artifacts"] if row["path"].endswith(".pdf"))
    assert row["sha256"] == hashlib.sha256(prepared.pdf_bytes).hexdigest()
    assert archive["authorization"]["source_pdf_sha256"] == hashlib.sha256(pending.body).hexdigest()
    assert archive["authorization"]["source_report_artifact_digest"] == identity["report_artifact_digest"]
    assert archive["authorization"]["human_reviewed"] is False
    assert archive["authorization"]["security_certification"] is False
    assert archive["client_delivery_allowed"] is True
    source = PdfReader(io.BytesIO(pending.body))
    authorized = PdfReader(io.BytesIO(prepared.pdf_bytes))
    assert len(authorized.pages) == len(source.pages) + 1
    certificate = " ".join(authorized.pages[0].extract_text().split())
    if locale == "es-MX":
        assert "EVALUACIÓN TÉCNICA AUTOMATIZADA AUTORIZADA" in certificate
        assert "Certificado de autorización de entrega al cliente" in certificate
        assert "Ningún especialista humano en ciberseguridad revisó ni certificó este informe." in certificate
        assert "verificación lógica independiente" in certificate
        assert "Client Delivery Authorization Certificate" not in certificate
    else:
        assert "AUTHORIZED AUTOMATED TECHNICAL ASSESSMENT" in certificate
        assert "Client Delivery Authorization Certificate" in certificate
        assert "No human cybersecurity specialist reviewed or certified this report." in certificate
    assert identity["artifact_digests"]["pdf"]["sha256"] in certificate
    assert record["identity"]["commit_sha"] in certificate
    assert authorized.outline[0].title == LABELS[locale][0]
    assert authorized.outline[1][0].title == LABELS[locale][1]
    assert authorized.get_destination_page_number(authorized.outline[0]) == 1
    assert authorized.get_destination_page_number(authorized.outline[1][0]) == 2
    internal = authorized.pages[1]["/Annots"][0].get_object()["/Dest"]
    assert internal[0].idnum == authorized.pages[2].indirect_reference.idnum
    for i, label in enumerate(LABELS[locale]):
        assert label in authorized.pages[i + 1].extract_text()
    for i, page in enumerate(source.pages):
        after = authorized.pages[i + 1]
        assert tuple(page.mediabox) == tuple(after.mediabox)
        assert page.get_contents().get_data() == after.get_contents().get_data()
    assert record == original


@pytest.mark.parametrize("mutate", [lambda r: r.update(revision=8),
                                     lambda r: r["reports"].update(markdown="other edition"),
                                     lambda r: r.update(terminal=False),
                                     lambda r: r.update(client_delivery_allowed=True)])
def test_seam_cannot_prepare_stale_or_out_of_lifecycle_input(mutate, monkeypatch):
    record, _ = _fixture("es-MX")
    identity = review_artifact_identity(record)
    mutate(record)
    monkeypatch.setattr(delivery, "build_authorized_report_pdf",
                        lambda *_a, **_kw: pytest.fail("invalid source reached renderer"))
    with pytest.raises(ValueError, match="stale_review_artifact|automated_delivery_requires_"):
        delivery._prepare_automated_delivery_pdf(
            record, expected_artifact_identity=identity, authorized_at=TIMESTAMP,
        )


@pytest.mark.parametrize("boundary", ["identity_declaration", "package_declaration", "canonical_locale"])
def test_automated_certificate_rejects_inconsistent_retained_language(boundary, monkeypatch):
    record, _ = _fixture("es-MX")
    if boundary == "identity_declaration":
        record["identity"] = dict(record["identity"], report_language="en")
    elif boundary == "package_declaration":
        record["reports"]["locale"] = "en"
    else:
        record["reports"]["json"]["assessment"]["locale"] = "en"
    monkeypatch.setattr(delivery, "build_authorized_report_pdf",
                        lambda *_a, **_kw: pytest.fail("ambiguous locale reached renderer"))
    with pytest.raises(ValueError, match="report_language|retained_language"):
        delivery._prepare_automated_delivery_pdf(
            record, expected_artifact_identity=review_artifact_identity(record),
            authorized_at=TIMESTAMP,
        )


@pytest.mark.parametrize(("locale", "disclosure", "purpose"), [
    ("en", "Human reviewed NO", "NICO authorizes delivery"),
    ("es-MX", "Revisión humana NO", "NICO autoriza la entrega"),
])
def test_native_requester_certificate_names_its_own_issuer(locale, disclosure, purpose, monkeypatch, tmp_path):
    record, _ = _scored_fixture(locale, monkeypatch, tmp_path)
    prepared = _prepare_render_fixture(
        record, expected_artifact_identity=review_artifact_identity(record),
        authorized_at=TIMESTAMP, native_requester=True,
    )
    from nico.ordinary_delivery_scores import verify_issued_scores
    reader = PdfReader(io.BytesIO(prepared.pdf_bytes), strict=True)
    cover = " ".join(reader.pages[0].extract_text().split())
    rows = [line.strip() for line in reader.pages[1].extract_text().splitlines() if line.strip()]
    verify_issued_scores(reader, rows, locale, prepared.source_package["json"]["assessment"])
    assert prepared.authorization["authorizer_identity"] == "NICO"
    assert prepared.authorization["human_reviewed"] is False
    assert disclosure in cover and purpose in cover and "SARA" not in cover


def test_untrusted_language_preference_does_not_translate_english_edition(monkeypatch, tmp_path):
    record, _ = _scored_fixture("en", monkeypatch, tmp_path)
    record["report_language"] = "es-MX"  # cannot overrule native signed report identity
    prepared = _prepare_render_fixture(
        record, expected_artifact_identity=review_artifact_identity(record),
        authorized_at=TIMESTAMP,
    )
    certificate = PdfReader(io.BytesIO(prepared.pdf_bytes)).pages[0].extract_text()
    assert "Client Delivery Authorization Certificate" in certificate
    assert "Certificado de autorización" not in certificate


def test_human_certificate_is_byte_identical_even_for_es_mx_language_argument():
    from nico.comprehensive_authorized_report_v1 import build_authorized_report_pdf

    record, _ = _fixture("es-MX")
    source = base64.b64decode(record["reports"]["pdf_base64"])
    arguments = dict(
        identity=record["identity"],
        delivery_authorization={"authorized_at": TIMESTAMP, "authorizer_identity": "Synthetic reviewer"},
        source_pdf_sha256=hashlib.sha256(source).hexdigest(),
    )
    baseline = build_authorized_report_pdf(source, **arguments)
    assert build_authorized_report_pdf(source, report_language="es-MX", **arguments) == baseline


def _pilot_fixture(locale):
    from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID
    from nico.self_serve_candidate.pilot_receipt import MARKER

    record, _ = _fixture(locale)
    report = record["reports"]
    report_id = "requester-pilot-" + record["identity"]["run_id"]
    report["report_id"] = report_id
    report["json"].update({MARKER: True, "report_id": report_id})
    report["canonical_truth_sha256"] = canonical_sha256(report["json"])
    record["stage_results"] = {FINAL_REPORT_STAGE_ID: {MARKER: True}}
    return record


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_private_test_receipt_excludes_source_pages_and_has_its_own_grant_purpose(locale):
    from nico.self_serve_candidate.issuer_worker import _Ineligible, _verify_certificate
    from nico.self_serve_candidate.pilot_receipt import DISCLOSURES
    from pypdf import PdfWriter

    record = _pilot_fixture(locale)
    args = {"expected_artifact_identity": review_artifact_identity(record), "authorized_at": TIMESTAMP}
    with pytest.raises(ValueError, match="pilot_fixture_in_ordinary_issuer"):
        delivery._prepare_automated_delivery_pdf(record, native_requester=True, **args)
    with pytest.raises(ValueError, match="pilot_requires_native_issuer"):
        delivery._prepare_automated_delivery_pdf(record, pilot=True, **args)
    prepared = delivery._prepare_automated_delivery_pdf(record, native_requester=True, pilot=True, **args)
    assert prepared.authorization["authorization_mode"] == "private_download_test"
    assert prepared.authorization["human_reviewed"] is False
    assert prepared.authorization["security_certification"] is False
    pages = PdfReader(io.BytesIO(prepared.pdf_bytes)).pages
    assert len(pages) == 1
    receipt = pages[0].extract_text()
    assert DISCLOSURES[locale] in receipt and LABELS[locale][0] not in receipt
    assert prepared.authorization["source_pdf_sha256"] == record["reports"]["pdf_sha256"]
    assert record["reports"]["pdf_sha256"] in receipt
    binding = {key: record["identity"][key] for key in ("repository", "run_id", "commit_sha")}
    binding["locale"] = locale
    _verify_certificate(prepared.pdf_bytes, **binding, pilot=True)
    with pytest.raises(_Ineligible):
        _verify_certificate(prepared.pdf_bytes, **binding)
    for key in binding:
        other = ("es-MX" if locale == "en" else "en") if key == "locale" else "different"
        with pytest.raises(_Ineligible):
            _verify_certificate(prepared.pdf_bytes, **{**binding, key: other}, pilot=True)
    writer = PdfWriter()
    writer.add_page(pages[0])
    writer.add_blank_page(width=500, height=500)
    extra = io.BytesIO()
    writer.write(extra)
    with pytest.raises(_Ineligible):
        _verify_certificate(extra.getvalue(), **binding, pilot=True)


@pytest.mark.parametrize("missing", ["stage", "canonical", "report_id", "all"])
def test_partial_or_unmarked_fixtures_cannot_receive_a_private_test_receipt(missing):
    from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID
    from nico.self_serve_candidate.pilot_receipt import MARKER, require_fixture_mode

    record = _pilot_fixture("en")
    canonical = record["reports"]["json"]
    if missing in ("stage", "all"):
        del record["stage_results"][FINAL_REPORT_STAGE_ID][MARKER]
    if missing in ("canonical", "all"):
        del canonical[MARKER]
    if missing in ("report_id", "all"):
        canonical["report_id"] = "other"
    with pytest.raises(ValueError, match="pilot_fixture_required"):
        require_fixture_mode(record, canonical, pilot=True)
    if missing != "all":
        with pytest.raises(ValueError, match="pilot_fixture_in_ordinary_issuer"):
            require_fixture_mode(record, canonical, pilot=False)
