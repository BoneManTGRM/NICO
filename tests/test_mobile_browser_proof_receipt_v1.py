import json
from pathlib import Path

import pytest
import yaml

from scripts import comprehensive_source_receipt_v1 as receipts
from scripts import mobile_browser_proof_receipt_v1 as browser_receipt
from test_comprehensive_source_receipt_v1 import _inputs


def browser_fixture(tmp_path, browser):
    private_source, bindings = _inputs(tmp_path)
    source_file = receipts.write_source_receipt(private_source, tmp_path / "source", **bindings)
    source = receipts.load_source_receipt(source_file, **bindings)
    language, digest = {
        "chromium": ("en", "english_pdf_sha256"),
        "webkit": ("es-MX", "spanish_pdf_sha256"),
    }[browser]
    env = {
        "GITHUB_RUN_ID": "789",
        "GITHUB_RUN_ATTEMPT": "2",
        "RELEASE_SHA": source["release_sha"],
        "NICO_PRODUCTION_FIXTURE_SHA": source["assessed_commit_sha"],
        "NICO_PRODUCTION_SMOKE_REPOSITORY": source["repository"],
        "SOURCE_RUN_ID": source["source_workflow_run_id"],
        "SOURCE_RUN_ATTEMPT": source["source_workflow_run_attempt"],
    }
    proof = {
        "status": "passed",
        "ui_locale": language,
        "real_device_tested": False,
        "expected_sha": source["release_sha"],
        "ui_review_pdf_requested_report_language": language,
        "ui_review_pdf_action_kind": "localized-draft-pending-approval",
        "ui_review_pdf_download_sha256": source[digest],
        "ui_review_pdf_actual_blob_bytes_verified": True,
        "ui_review_pdf_actual_response_count": 1,
        "private_report_data": "PRIVATE_TEST_SENTINEL",
        **{key: source[key] for key in ("source_proof_sha256", "run_id", "assessed_commit_sha",
                "source_workflow_run_id", "source_workflow_run_attempt", "canonical_truth_sha256")},
    }
    return source_file, env, proof


@pytest.mark.parametrize("browser", ["chromium", "webkit"])
@pytest.mark.parametrize("fault", [None, "status", "ui_review_pdf_download_sha256",
                                   "run_id", "canonical_truth_sha256", "source_proof_sha256",
                                   "source_workflow_run_attempt", "real_device_tested",
                                   "ui_review_pdf_actual_response_count"])
def test_browser_archive_contains_only_validated_receipt(tmp_path, browser, fault):
    source, env, proof = browser_fixture(tmp_path, browser)
    output = tmp_path / "public"
    for name in ("live.png", "proof.log", "export.zip", "full-report.json", "en.pdf"):
        (tmp_path / name).write_text("PRIVATE_TEST_SENTINEL")
    if fault:
        proof[fault] = True if fault == "ui_review_pdf_actual_response_count" else "PRIVATE_TEST_SENTINEL"
        with pytest.raises(ValueError, match="invalid_browser_observation"):
            browser_receipt.stage(browser, proof, source, output, env)
        assert not output.exists()
    else:
        browser_receipt.stage(browser, proof, source, output, env)
        assert [p.name for p in output.iterdir()] == ["browser-receipt.json"]
        raw = (output / "browser-receipt.json").read_bytes()
        assert len(raw) < 2048 and b"PRIVATE_TEST_SENTINEL" not in raw
        public = json.loads(raw)
        assert public["pdf_sha256"] == proof["ui_review_pdf_download_sha256"]
        assert public["run_id"] == proof["run_id"] and public["workflow_run_attempt"] == "2"
        assert public["real_device_tested"] is False and public["client_delivery_allowed"] is False


@pytest.mark.parametrize("workflow", ["mobile-restart-production-proof", "ios-webkit-paint-proof"])
def test_only_success_can_upload_the_single_validated_live_receipt(workflow):
    jobs = yaml.safe_load(Path(f".github/workflows/{workflow}.yml").read_bytes())["jobs"]
    job = next(job for job in jobs.values() if job.get("environment") == "production-smoke")
    steps = job["steps"]
    stage = next(step for step in steps if step["name"] == "Stage validated browser receipt")
    upload, = [step for step in steps if "actions/upload-artifact@" in step.get("uses", "")]
    full_gate = next(step for step in steps if step["name"].startswith("Require passing"))
    assert steps.index(full_gate) < steps.index(stage) < steps.index(upload)
    assert upload["if"] == "success()" and stage.get("if", "success()") == "success()"
    assert upload["with"]["path"] == "${{ runner.temp }}/nico-browser-receipt/browser-receipt.json"
    assert upload["with"]["if-no-files-found"] == "error"
