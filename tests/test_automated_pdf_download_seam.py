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
from nico.self_serve_candidate.report_evidence import original_report_evidence


TIMESTAMP = "2026-08-21T16:00:00Z"
LABELS = {"en": ("Technical evidence", "Measured results"),
          "es-MX": ("Evidencia técnica", "Resultados medidos")}


def _fixture(locale):
    identity = {"run_id": "comprun_synthetic_native", "repository": "Example/Fixture",
                "commit_sha": "a" * 40, "evidence_ledger_id": "ledger_synthetic_native",
                "report_language": locale}
    canonical = {"report_id": "synthetic_native", "identity": identity, "assessment": {}}
    buffer = io.BytesIO()
    composer = canvas.Canvas(buffer, invariant=1)
    for index, title in enumerate(LABELS[locale]):
        composer.setPageSize((595 + index * 20, 842 - index * 32))
        composer.rect(25, 30, 200, 20)
        composer.bookmarkPage(f"fixture-{index}")
        composer.addOutlineEntry(title, f"fixture-{index}", level=index)
        if index == 0:
            composer.linkRect("", "fixture-1", (25, 30, 225, 50))
        composer.drawString(37, 600, title)
        composer.showPage()
    composer.save()
    pdf = buffer.getvalue()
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


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_one_exact_pdf_for_authorized_zip_and_direct_response_candidate(locale, monkeypatch):
    record, status = _fixture(locale)
    original = deepcopy(record)
    identity = review_artifact_identity(record)
    pending = build_same_run_locale_pdf_response(status, locale)
    assert pending.headers["x-nico-report-language"] == locale
    assert pending.headers["x-nico-approval-status"] == "pending_human_approval"
    assert pending.headers["x-nico-client-delivery-allowed"] == "false"
    prepared = delivery._prepare_automated_delivery_pdf(
        record, expected_artifact_identity=identity, authorized_at=TIMESTAMP,
    )
    # If future attachment plumbing reuses this sealed artifact, ZIP assembly may
    # consume it without asking the report renderer to build an independent copy.
    monkeypatch.setattr(delivery, "_prepare_automated_delivery_pdf", lambda *_a, **_kw: prepared)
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
    for i, page in enumerate(source.pages):
        after = authorized.pages[i + 1]
        assert tuple(page.mediabox) == tuple(after.mediabox)
        assert LABELS[locale][i] in after.extract_text()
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
def test_native_requester_certificate_names_its_own_issuer(locale, disclosure, purpose):
    record, _ = _fixture(locale)
    prepared = delivery._prepare_automated_delivery_pdf(
        record, expected_artifact_identity=review_artifact_identity(record),
        authorized_at=TIMESTAMP, native_requester=True, original_evidence=original_report_evidence(record),
    )
    cover = " ".join(PdfReader(io.BytesIO(prepared.pdf_bytes)).pages[0].extract_text().split())
    assert prepared.authorization["authorizer_identity"] == "NICO"
    assert prepared.authorization["human_reviewed"] is False
    assert prepared.authorization["assessment_evidence_sha256"] in cover
    assert prepared.authorization["report_language"] == locale
    assert prepared.authorization["final_pdf_sha256"] == hashlib.sha256(prepared.pdf_bytes).hexdigest()
    assert prepared.authorization["final_pdf_size_bytes"] == len(prepared.pdf_bytes)
    sealed = dict(prepared.authorization)
    assert sealed.pop("authorization_sha256") == canonical_sha256(sealed)
    assert disclosure in cover and purpose in cover and "SARA" not in cover


@pytest.mark.parametrize("field", ["canonical_truth_sha256", "pdf_sha256"])
def test_requester_rejects_a_stale_source_seal(field):
    record, _ = _fixture("en")
    original = original_report_evidence(record)
    record["reports"][field] = "0" * 64
    with pytest.raises(ValueError, match="source_seal_mismatch"):
        delivery._prepare_automated_delivery_pdf(
            record, expected_artifact_identity=review_artifact_identity(record),
            authorized_at=TIMESTAMP, native_requester=True, original_evidence=original,
        )


def test_requester_edition_cannot_supply_its_own_original():
    record, _ = _fixture("en")
    with pytest.raises(ValueError, match="original_report_evidence_required"):
        delivery._prepare_automated_delivery_pdf(record, expected_artifact_identity=review_artifact_identity(record),
                                                 native_requester=True)


def test_untrusted_language_preference_does_not_translate_english_edition():
    record, _ = _fixture("en")
    record["report_language"] = "es-MX"  # cannot overrule native signed report identity
    prepared = delivery._prepare_automated_delivery_pdf(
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


@pytest.mark.parametrize("locale", ["en", "es-MX"])
@pytest.mark.parametrize("native_requester", [False, True])
def test_automated_certificate_and_cover_agree_on_delivery_and_review(locale, native_requester):
    from nico.v2_dark_branded_cover import _cover

    record, _ = _fixture(locale)
    package = record["reports"]
    spanish = locale == "es-MX"
    from pypdf import PdfWriter
    from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY

    boundary = ES_BOUNDARY if spanish else EN_BOUNDARY
    run_id = record["identity"]["run_id"]
    package["json"]["assessment"].update(technical_score=None, canonical_evidence_adjusted_score=0)
    package["canonical_truth_sha256"] = canonical_sha256(package["json"])
    original_cover = _cover(package["json"], spanish=spanish)
    # A second page exercises the renderer's run-prefixed footer and preserves
    # an unrelated sentence about a historical draft in the report body.
    body = io.BytesIO()
    canvas_doc = canvas.Canvas(body, invariant=1)
    history = "Borrador anterior archivado." if spanish else "A previous draft was archived."
    canvas_doc.drawString(42, 600, history)
    canvas_doc.drawString(39.6, 27.36, f"NICO Comprehensive · {run_id} · {boundary}")
    canvas_doc.save()
    writer = PdfWriter()
    writer.add_page(PdfReader(io.BytesIO(original_cover)).pages[0])
    writer.add_page(PdfReader(io.BytesIO(body.getvalue())).pages[0])
    output = io.BytesIO()
    writer.write(output)
    source_pdf = output.getvalue()
    package["pdf_base64"] = base64.b64encode(source_pdf).decode()
    package["pdf_sha256"] = hashlib.sha256(source_pdf).hexdigest()
    prepared = delivery._prepare_automated_delivery_pdf(
        record, expected_artifact_identity=review_artifact_identity(record),
        authorized_at=TIMESTAMP, native_requester=native_requester,
        original_evidence=original_report_evidence(record) if native_requester else None,
    )
    review = "REVISIÓN HUMANA" if spanish else "HUMAN REVIEW"
    client = "ENTREGA AL CLIENTE" if spanish else "CLIENT DELIVERY"
    pending, blocked = ("Pendiente", "Bloqueada") if spanish else ("Pending", "Blocked")
    authorized = "Autorizada" if spanish else "Authorized"
    source = " ".join(PdfReader(io.BytesIO(source_pdf)).pages[0].extract_text().split())
    pages = PdfReader(io.BytesIO(prepared.pdf_bytes)).pages
    certificate = " ".join(pages[0].extract_text().split())
    cover = " ".join(pages[1].extract_text().split())
    assert f"{review} {pending} {client} {blocked}" in source
    assert f"{review} No {client} {authorized}" in cover
    assert ("Revisión humana NO" if spanish else "Human reviewed NO") in certificate
    assert ("ENTREGA AL CLIENTE AUTORIZADA" if spanish else "CLIENT DELIVERY AUTHORIZED") in certificate

    strapline = ("SOLO LECTURA · INSTANTÁNEA INMUTABLE" if spanish else "READ-ONLY · IMMUTABLE SNAPSHOT")
    old_review = "REVISIÓN HUMANA REQUERIDA" if spanish else "HUMAN REVIEW REQUIRED"
    assert f"{strapline} · {old_review}" in source
    assert f"{strapline} · {old_review}" not in cover
    assert strapline in cover
    old_delivery = ("La entrega al cliente permanece bloqueada hasta la aprobación humana autorizada explícita"
                    if spanish else "Client delivery remains blocked until explicit authorized human approval")
    assert old_delivery in source and old_delivery not in cover
    assert ("La entrega al cliente queda autorizada" if spanish else "Client delivery authorized") in cover
    final = ("FINAL AUTORIZADO · VERIFICACIÓN AUTOMATIZADA REGISTRADA · ENTREGA AL CLIENTE AUTORIZADA"
             if spanish else "AUTHORIZED FINAL · AUTOMATED VERIFICATION RECORDED · CLIENT DELIVERY AUTHORIZED")
    assert final in cover and boundary not in cover
    body_text = " ".join(pages[2].extract_text().split())
    assert f"NICO Comprehensive · {run_id} · {final}" in body_text
    assert boundary not in body_text and history in body_text

    if native_requester:
        from nico.self_serve_candidate.issuer_worker import _Ineligible, _expected_cover_facts, _verify_printed_cover

        scope = {"locale": locale, "repository": record["identity"]["repository"],
                 "commit_sha": record["identity"]["commit_sha"]}
        assessment = package["json"]["assessment"]
        facts = _expected_cover_facts(assessment, **scope)
        assert facts[52, 625] == ("SIN PUNTUACIÓN" if spanish else "NOT SCORED")
        assert facts[186.25, 625] == "0/100"
        _verify_printed_cover(prepared.pdf_bytes, facts)
        swapped = _expected_cover_facts({**assessment, "technical_score": 0,
                                         "canonical_evidence_adjusted_score": None}, **scope)
        with pytest.raises(_Ineligible):
            _verify_printed_cover(prepared.pdf_bytes, swapped)
        with pytest.raises(_Ineligible):
            _expected_cover_facts({"technical_score": 0}, **scope)


def test_ordinary_activation_checks_both_final_covers_against_original_assessment():
    from nico.self_serve_candidate.bilingual_seal import RetainedEdition
    from nico.self_serve_candidate.issuer_worker import _Ineligible
    from nico.self_serve_candidate.report_issuance import _verify_activation_covers
    from nico.self_serve_candidate.sealed_readback import SealedPdf
    from nico.v2_dark_branded_cover import _cover

    def authored_record(locale, score):
        record, _ = _fixture(locale)
        # This cover-only case intentionally has no applicable snapshot table.
        record["stage_results"] = {}
        package = record["reports"]
        canonical = package["json"]
        canonical["identity"]["run_id"] = record["identity"]["run_id"] = "comprun_5251" + "e" * 28
        canonical["assessment"].update(technical_score=score, canonical_evidence_adjusted_score=70)
        body = _cover(canonical, spanish=locale == "es-MX")
        package.update(canonical_truth_sha256=canonical_sha256(canonical),
                       pdf_base64=base64.b64encode(body).decode(), pdf_sha256=hashlib.sha256(body).hexdigest())
        return record

    def final_covers(score):
        root = authored_record("en", score)
        original = original_report_evidence(root)
        editions = {}
        for record in (root, authored_record("es-MX", score)):
            locale = record["identity"]["report_language"]
            prepared = delivery._prepare_automated_delivery_pdf(
                record, expected_artifact_identity=review_artifact_identity(record),
                authorized_at=TIMESTAMP, native_requester=True, original_evidence=original,
            )
            seal = SealedPdf(prepared.authorization["final_pdf_sha256"], prepared.authorization["final_pdf_size_bytes"])
            editions[locale] = RetainedEdition(locale, seal, prepared.pdf_bytes)
        return root, editions

    root, correct = final_covers(73)
    _, changed = final_covers(37)

    def verify(pair):
        _verify_activation_covers(root, {locale: ed.binding for locale, ed in pair.items()}, tuple(pair.values()))

    verify(correct)
    for locale in ("en", "es-MX"):
        # Each substitute has a valid seal for its own bytes and a wrong printed score.
        with pytest.raises(_Ineligible):
            verify({**correct, locale: changed[locale]})


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_automated_text_exports_replace_authored_status_and_remove_terminal_draft_comment(locale):
    spanish = locale == "es-MX"
    draft = ("BORRADOR AUTOMATIZADO · APROBACIÓN HUMANA PENDIENTE · ENTREGA AL CLIENTE BLOQUEADA"
             if spanish else "DRAFT — HUMAN REVIEW REQUIRED — CLIENT DELIVERY NOT AUTHORIZED")
    final = ("FINAL AUTORIZADO · VERIFICACIÓN AUTOMATIZADA REGISTRADA · ENTREGA AL CLIENTE AUTORIZADA"
             if spanish else "AUTHORIZED FINAL · AUTOMATED VERIFICATION RECORDED · CLIENT DELIVERY AUTHORIZED")
    marker = "<!-- CLIENT DELIVERY BLOCKED · PENDING HUMAN APPROVAL -->"
    from nico.comprehensive_authorized_report_v1 import authorized_text

    for wrap in ("**{}**", '<span class="badge">{}</span>', '<p class="warning">{}</p>'):
        source = wrap.format(draft) + "\n" + marker + "\n"
        assert authorized_text(source, authorization_mode="human") == source
        assert delivery._authorized_export_text(source).strip() == wrap.format(final)


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_exact_run_footer_check_preserves_historical_prose(locale):
    from nico.comprehensive_authorized_report_v1 import _automated_draft_labels, _has_draft_banner
    from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY

    run_id = "comprun_footer"
    label = ES_BOUNDARY if locale == "es-MX" else EN_BOUNDARY
    footer = f"NICO Comprehensive · {run_id} · {label}"
    exact = _automated_draft_labels(run_id)
    assert _has_draft_banner(footer, exact)
    assert not _has_draft_banner("«" + footer + "»", exact)
