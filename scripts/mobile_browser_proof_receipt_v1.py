"""Stage the allowlisted public receipt after the private full browser gate passes."""

import argparse
import json
import os
import re
from pathlib import Path

from .comprehensive_source_receipt_v1 import load_source_receipt


def stage(browser, proof, source_receipt, output_dir, env):
    language, digest_field = {
        "chromium": ("en", "english_pdf_sha256"),
        "webkit": ("es-MX", "spanish_pdf_sha256"),
    }[browser]
    source = load_source_receipt(
        source_receipt,
        expected_sha=env["RELEASE_SHA"],
        expected_proof_tool_sha=env["RELEASE_SHA"],
        expected_assessed_commit=env["NICO_PRODUCTION_FIXTURE_SHA"],
        repository=env["NICO_PRODUCTION_SMOKE_REPOSITORY"],
        source_workflow_run_id=env["SOURCE_RUN_ID"],
        source_workflow_run_attempt=env["SOURCE_RUN_ATTEMPT"],
    )
    expected = {
        "status": "passed",
        "ui_locale": language,
        "real_device_tested": False,
        "source_proof_sha256": source["source_proof_sha256"],
        "expected_sha": source["release_sha"],
        "assessed_commit_sha": source["assessed_commit_sha"],
        "source_workflow_run_id": source["source_workflow_run_id"],
        "source_workflow_run_attempt": source["source_workflow_run_attempt"],
        "run_id": source["run_id"],
        "canonical_truth_sha256": source["canonical_truth_sha256"],
        "ui_review_pdf_download_sha256": source[digest_field],
        "ui_review_pdf_requested_report_language": language,
        "ui_review_pdf_action_kind": "localized-draft-pending-approval",
        "ui_review_pdf_actual_blob_bytes_verified": True,
        "ui_review_pdf_actual_response_count": 1,
    }
    for key, value in expected.items():
        if type(proof.get(key)) is not type(value) or proof[key] != value:
            raise ValueError(f"invalid_browser_observation_{key}")
    run, attempt = env["GITHUB_RUN_ID"], env["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"[1-9][0-9]{0,19}", run) or not re.fullmatch(r"[1-9][0-9]{0,9}", attempt):
        raise ValueError("invalid_browser_workflow_identity")
    receipt = {
        "artifact_schema": "nico.browser-proof-receipt.v1",
        "status": "passed",
        "browser": browser,
        "real_device_tested": False,
        "report_language": language,
        "workflow_run_id": run,
        "workflow_run_attempt": attempt,
        "pdf_sha256": source[digest_field],
        **{key: source[key] for key in (
            "source_workflow_run_id", "source_workflow_run_attempt", "source_proof_sha256",
            "run_id", "release_sha", "assessed_commit_sha", "canonical_truth_sha256",
            "approval_status", "client_delivery_allowed",
        )},
    }
    output_dir.mkdir(mode=0o700, exist_ok=False)
    with (output_dir / "browser-receipt.json").open("x", encoding="ascii") as stream:
        json.dump(receipt, stream, sort_keys=True, separators=(",", ":"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=("chromium", "webkit"), required=True)
    parser.add_argument("--proof", type=Path, required=True)
    parser.add_argument("--source-receipt", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    stage(args.browser, json.loads(args.proof.read_bytes()), args.source_receipt, args.output_dir, os.environ)
