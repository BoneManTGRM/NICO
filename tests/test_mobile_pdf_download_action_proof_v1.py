import hashlib
from pathlib import Path

import pytest

from scripts import mobile_pdf_download_action_proof_v1 as proof


def test_mobile_pdf_download_proof_tracks_localized_draft_contract() -> None:
    run_id = "comprun_contract"

    en_path, en_filename = proof._localized_pdf_contract(run_id, "en")
    assert en_path == (
        "/api/nico/assessment/comprehensive-run/comprun_contract/"
        "localized-report/en/pdf"
    )
    assert en_filename == (
        "nico-comprehensive-comprun_contract-en-"
        "AUTOMATED-DRAFT-PENDING-APPROVAL.pdf"
    )

    es_path, es_filename = proof._localized_pdf_contract(run_id, "es-MX")
    assert es_path == (
        "/api/nico/assessment/comprehensive-run/comprun_contract/"
        "localized-report/es-MX/pdf"
    )
    assert es_filename == (
        "nico-comprehensive-comprun_contract-es-MX-"
        "AUTOMATED-DRAFT-PENDING-APPROVAL.pdf"
    )


def test_mobile_pdf_download_proof_reuses_one_direct_verification_per_page_run() -> None:
    class Page:
        pass

    calls: list[tuple[object, str, str]] = []

    def current(page: object, frontend_origin: str, run_id: str) -> dict[str, object]:
        calls.append((page, frontend_origin, run_id))
        return {
            "pdf_sha256": "a" * 64,
            "canonical_truth_sha256": "b" * 64,
            "pdf_run_identity_verified": True,
            "pdf_signature_verified": True,
        }

    cache: dict[tuple[int, str, str], dict[str, object]] = {}
    page = Page()
    first, first_reused = proof._reuse_direct_verification(
        cache,
        current,
        page,
        "https://app.nicoaudit.com/",
        "comprun_contract",
    )
    second, second_reused = proof._reuse_direct_verification(
        cache,
        current,
        page,
        "https://app.nicoaudit.com",
        "comprun_contract",
    )
    second["pdf_sha256"] = "changed"
    third, third_reused = proof._reuse_direct_verification(
        cache,
        current,
        page,
        "https://app.nicoaudit.com",
        "comprun_contract",
    )

    assert calls == [(page, "https://app.nicoaudit.com/", "comprun_contract")]
    assert first_reused is False
    assert second_reused is True
    assert third_reused is True
    assert first["pdf_sha256"] == "a" * 64
    assert third["pdf_sha256"] == "a" * 64


def test_mobile_pdf_download_proof_tracks_exact_accepted_edition_contract() -> None:
    contract = proof._pdf_action_contract(
        "comprun_contract",
        "es-MX",
        proof.ACCEPTED_PDF_KIND,
    )

    assert contract["path"] == (
        "/api/nico/assessment/comprehensive-run/comprun_contract/report/pdf"
    )
    assert contract["fallback_filename"] == (
        "nico-comprehensive-comprun_contract-APPROVED-ACCEPTED-EDITION.pdf"
    )
    assert contract["lifecycle"] == "exact-approved-accepted-edition"


def test_mobile_pdf_download_proof_selects_locale_and_lifecycle_fail_closed() -> None:
    draft = {
        "kind": proof.DRAFT_PDF_KIND,
        "report_language": "es-MX",
        "visible": True,
        "enabled": True,
    }
    accepted = {
        "kind": proof.ACCEPTED_PDF_KIND,
        "report_language": "en",
        "visible": True,
        "enabled": True,
    }

    assert proof._choose_pdf_action([draft], "es-MX") == draft
    assert proof._choose_pdf_action([accepted], "en") == accepted
    assert proof._choose_pdf_action([accepted, draft], "es-MX") == draft

    with pytest.raises(AssertionError):
        proof._choose_pdf_action([accepted, draft], "en")
    with pytest.raises(AssertionError):
        proof._choose_pdf_action(
            [{**draft, "kind": "unknown-lifecycle"}],
            "es-MX",
        )


def test_mobile_pdf_download_proof_accepts_canonical_repository_qualified_response_filename() -> None:
    filename = (
        "nico-comprehensive-assessment-BoneManTGRM-NICO-comprun_contract-en-"
        "AUTOMATED-DRAFT-PENDING-APPROVAL.pdf"
    )
    disposition = f'attachment; filename="{filename}"'

    assert proof._validate_response_filename(
        disposition,
        "comprun_contract",
        "en",
    ) == filename

    with pytest.raises(AssertionError):
        proof._validate_response_filename(
            disposition,
            "comprun_other",
            "en",
        )

    with pytest.raises(AssertionError):
        proof._validate_response_filename(
            disposition.replace("PENDING-APPROVAL", "APPROVED"),
            "comprun_contract",
            "en",
        )


def test_mobile_pdf_download_proof_uses_real_anchor_contract_not_download_events() -> None:
    source = Path("scripts/mobile_pdf_download_action_proof_v1.py").read_text(encoding="utf-8")

    assert "with page.expect_download" not in source
    assert "with page.expect_request" not in source
    assert "download.failure()" not in source
    assert "download.path()" not in source
    assert "download.save_as(" not in source
    assert "HTMLAnchorElement.prototype.click =" not in source
    assert 'document.addEventListener("click", captureAnchorClick, true)' in source
    assert source.count("document.removeEventListener(") == 2
    assert "window.__nicoAcceptancePdfClickCapture" in source
    assert "window.__nicoReviewPdfAnchorClickCount" in source
    assert "assert anchor_click_count == 1" in source
    assert 'browser_context.on("request", observe_gesture_request)' not in source
    assert "MutationObserver" in source
    assert 'data-nico-review-pdf-download="true"' in source
    assert "window.__nicoReviewPdfDownloadHref" in source
    assert "window.__nicoAcceptancePdfAnchor" in source
    assert "unquote(parsed_anchor.path) == artifact_url_suffix" in source
    assert "_fetch_captured_pdf(" in source
    assert "read_source_receipt(source_proof_path)" in source
    assert "_validate_response_filename(" in source
    assert 're.fullmatch(r"[0-9a-f]{64}", header_sha)' in source
    assert "assert header_sha == observed_sha" in source
    assert 'response.headers.get("x-nico-canonical-truth-sha256")' in source
    assert 'captured["canonical_truth_sha256"] == direct_canonical_truth_sha256' in source
    assert "_reuse_direct_verification(" in source
    assert '"ui_review_pdf_direct_verification_reused": direct_reused' in source
    assert 'x-nico-accepted-pdf-sha256' in source
    assert '"ui_review_pdf_action_kind": action_kind' in source
    assert '"ui_review_pdf_network_path": artifact_url_suffix' in source
    assert '"ui_review_pdf_original_page_visible_after_action": True' in source
    assert proof.DEPRECATED_PLAYWRIGHT_DOWNLOAD_API_MARKER == (
        "page.expect_download(timeout=240_000)"
    )



@pytest.mark.parametrize(
    "fault",
    [None, "body", "run", "source", "language", "truth", "hash", "approval", "delivery", "rerun"],
)
def test_ui_pdf_response_validation_preserves_integrity_and_authority(fault: str | None) -> None:
    pdf = b"%PDF-1.7\n" + b"SYNTHETIC retained report bytes\n" * 100
    sha = hashlib.sha256(pdf).hexdigest()
    headers = {
        "x-nico-artifact-sha256": sha,
        "x-nico-pdf-sha256": sha,
        "x-nico-run-id": "comprun_synthetic",
        "x-nico-commit-sha": "c" * 40,
        "x-nico-canonical-truth-sha256": "b" * 64,
        "x-nico-report-language": "en",
        "x-nico-assessment-rerun": "false",
        "x-nico-approval-status": "pending_human_approval",
        "x-nico-delivery-status": "blocked_pending_human_approval",
        "x-nico-client-delivery-allowed": "false",
    }
    faults = {
        "run": ("x-nico-run-id", "comprun_other"),
        "source": ("x-nico-commit-sha", "d" * 40),
        "language": ("x-nico-report-language", "es-MX"),
        "truth": ("x-nico-canonical-truth-sha256", "missing"),
        "hash": ("x-nico-artifact-sha256", "0" * 64),
        "approval": ("x-nico-approval-status", "approved_final"),
        "delivery": ("x-nico-client-delivery-allowed", "true"),
        "rerun": ("x-nico-assessment-rerun", "true"),
    }
    if fault in faults:
        key, value = faults[fault]
        headers[key] = value

    class Response:
        ok = True
        status = 200

        def body(self) -> bytes:
            return pdf + (b"tampered" if fault == "body" else b"")

    response = Response()
    response.headers = headers
    if fault is not None:
        with pytest.raises(AssertionError):
            proof._validate_captured_pdf_response(
                response, "comprun_synthetic", action_kind=proof.DRAFT_PDF_KIND,
                report_language="en", expected_commit_sha="c" * 40,
            )
    else:
        captured = proof._validate_captured_pdf_response(
            response, "comprun_synthetic", action_kind=proof.DRAFT_PDF_KIND,
            report_language="en", expected_commit_sha="c" * 40,
        )
        assert captured["pdf_bytes"] == pdf
        assert captured["pdf_sha256"] == sha
        assert captured["accepted_edition_digest_verified"] is False


@pytest.mark.parametrize("tampered", [False, True])
def test_mobile_proof_checks_actual_blob_bytes_without_another_report_request(tampered: bool) -> None:
    pdf = b"%PDF-1.7\nSYNTHETIC"

    class Page:
        def evaluate(self, expression: str) -> list[int]:
            assert expression == "() => window.__nicoReviewPdfBlobBytes"
            return list(pdf + (b"tampered" if tampered else b""))

    captured = {"pdf_bytes": pdf, "pdf_sha256": hashlib.sha256(pdf).hexdigest()}
    if tampered:
        with pytest.raises(AssertionError):
            proof._verify_ui_blob_bytes(Page(), captured)
    else:
        proof._verify_ui_blob_bytes(Page(), captured)

@pytest.mark.parametrize("language", ["en", "es-MX"])
@pytest.mark.parametrize("fault", [None, "bytes", "truth", "run", "locale", "other_locale_digest"])
def test_browser_bytes_match_bound_source_receipt(language, fault):
    pdf = b"%PDF-1.7\nPRIVATE_BODY" + language.encode()
    other_language = "es-MX" if language == "en" else "en"
    receipt = {
        "run_id": "comprun_fixture",
        "canonical_truth_sha256": "a" * 64,
        "english_pdf_sha256": hashlib.sha256(b"%PDF-1.7\nPRIVATE_BODYen").hexdigest(),
        "spanish_pdf_sha256": hashlib.sha256(b"%PDF-1.7\nPRIVATE_BODYes-MX").hexdigest(),
    }
    captured = {
        "response_run_id": "comprun_other" if fault == "run" else receipt["run_id"],
        "response_report_language": other_language if fault == "locale" else language,
        "pdf_bytes": pdf + (b"changed" if fault == "bytes" else b""),
        "canonical_truth_sha256": "b" * 64 if fault == "truth" else receipt["canonical_truth_sha256"],
    }
    if fault == "other_locale_digest":
        captured["pdf_bytes"] = b"%PDF-1.7\nPRIVATE_BODY" + other_language.encode()
    if fault:
        with pytest.raises(ValueError, match="bound source receipt") as error:
            proof._require_source_ui_pdf_parity(captured, receipt, receipt["run_id"], language)
        assert "PRIVATE_BODY" not in str(error.value)
    else:
        proof._require_source_ui_pdf_parity(captured, receipt, receipt["run_id"], language)


def test_mobile_pdf_filename_accepts_retained_spanish_source_contract():
    run_id = "comprun_31da067415f8574209a638b88ff82b65"
    filename = (
        "nico-evaluacion-tecnica-integral-gitlab.com-gitlab-org-gitlab-test-"
        f"{run_id}-es-MX-AUTOMATED-DRAFT-PENDING-APPROVAL.pdf"
    )
    assert proof._validate_response_filename(
        f'attachment; filename="{filename}"', run_id, "es-MX"
    ) == filename


@pytest.mark.parametrize("fault", ["english_locale", "wrong_run", "wrong_suffix", "unknown_prefix"])
def test_mobile_pdf_retained_spanish_filename_preserves_identity_guards(fault):
    run_id = "comprun_31da067415f8574209a638b88ff82b65"
    filename = (
        "nico-evaluacion-tecnica-integral-gitlab.com-gitlab-org-gitlab-test-"
        f"{run_id}-es-MX-AUTOMATED-DRAFT-PENDING-APPROVAL.pdf"
    )
    language = "es-MX"
    if fault == "english_locale":
        filename = filename.replace("-es-MX-", "-en-")
        language = "en"
    elif fault == "wrong_run":
        filename = filename.replace(run_id, "comprun_" + "f" * 32)
    elif fault == "wrong_suffix":
        filename = filename.replace("AUTOMATED-DRAFT-PENDING-APPROVAL", "APPROVED")
    else:
        filename = filename.replace("nico-evaluacion-tecnica-integral-", "nico-unknown-document-")
    with pytest.raises(AssertionError):
        proof._validate_response_filename(
            f'attachment; filename="{filename}"', run_id, language
        )
