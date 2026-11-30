from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from scripts.nico_production_ci_fixture import fixture_identity
from scripts.unified_acceptance_receipt_v1 import FILENAME, decode_receipt, publish_receipt, read_receipt


def _evidence():
    repository, commit, _ = fixture_identity()
    run = "comprun_" + "b" * 32
    h = {
        "release_sha": "a" * 40, "assessed_commit_sha": commit, "run_id": run,
        "repository": repository, "source_proof_sha256": "b" * 64, "canonical_truth_sha256": "c" * 64,
        "source_workflow_run_id": "123", "source_workflow_run_attempt": "2",
        "english_pdf_sha256": "d" * 64, "spanish_pdf_sha256": "e" * 64,
        "approval_status": "pending_human_approval", "human_review_required": True,
        "human_review_completed": False, "client_delivery_allowed": False,
    }
    a = {
        **h, "status": "passed", "expected_deployed_sha": h["release_sha"], "unique_run_ids": [run],
        "passes_completed": 2, "passes_required": 2, "proof": {
            "same_immutable_completed_run": True, "phase1_binder_pdf_retained": True,
        },
        "retained_english_pdf": {"sha256": h["english_pdf_sha256"]},
        "runs": [{"locale": locale, "observation": {"pdf_ui_action_proofs": [
            {"ui_review_pdf_download_sha256": digest}, {"ui_review_pdf_download_sha256": digest}
        ]}} for locale, digest in (("es-MX", h["spanish_pdf_sha256"]), ("en", h["english_pdf_sha256"]))],
        "private_report": "PRIVATE REPORT CONTENT",
    }
    audit = {
        "status": "passed", "commit_sha": commit, "candidate_register_sha256_expected": "1" * 64,
        "candidate_register_sha256_observed": "1" * 64,
    }
    release = {"status": "passed", "expected_sha": h["release_sha"]}
    return a, h, audit, release


def test_publication_includes_only_verified_closed_receipt(tmp_path):
    here = tmp_path / "unified-public"
    for name in ("private.pdf", "exports.zip", "capture.png", "full.json", "errors.log"):
        (tmp_path / name).write_bytes(b"PRIVATE REPORT CONTENT")
    publish_receipt(here, *_evidence(), workflow_run_id="456", workflow_run_attempt="3")
    assert [p.name for p in here.iterdir()] == [FILENAME]
    raw = (here / FILENAME).read_bytes()
    assert b"PRIVATE REPORT CONTENT" not in raw
    assert read_receipt(here / FILENAME)["workflow_run_attempt"] == "3"
    with pytest.raises(ValueError):
        decode_receipt(raw.replace(b'"status":"passed"', b'"status":"PRIVATE LOG","status":"passed"'))
    payload = json.loads(raw)
    for key, bad in (("log", "PRIVATE LOG"), ("human_review_completed", 0), ("run_id", "private report"), ("repository", "other"),
                     ("english_pdf_sha256", payload["spanish_pdf_sha256"])):
        with pytest.raises(ValueError):
            decode_receipt(json.dumps(dict(payload, **{key: bad}), separators=(",", ":"), sort_keys=True).encode() + b"\n")


@pytest.mark.parametrize("failure", ["human_review", "source_attempt", "english_pass_one", "spanish_pass_two", "candidate", "audit"])
def test_no_public_output_on_failed_checks(failure, tmp_path):
    evidence = _evidence()
    a, h, audit, _ = evidence
    if failure == "human_review":
        h["human_review_completed"] = True
    elif failure == "source_attempt":
        a["source_workflow_run_attempt"] = "1"
    elif failure == "candidate":
        audit["candidate_register_sha256_expected"] = "0" * 64
    elif failure == "audit":
        audit["status"] = "failed"
    else:
        english = failure == "english_pass_one"
        a["runs"][int(english)]["observation"]["pdf_ui_action_proofs"][int(not english)]["ui_review_pdf_download_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        publish_receipt(tmp_path / "public", *evidence, workflow_run_id="456", workflow_run_attempt="3")
    assert not (tmp_path / "public").exists()


def test_only_fixed_receipt_can_be_uploaded_after_unified_checks():
    workflow = yaml.safe_load(Path(".github/workflows/two-service-production-acceptance.yml").read_text())
    steps = workflow["jobs"]["live-production"]["steps"]
    publish, = [step for step in steps if "actions/upload-artifact@" in step.get("uses", "")]
    assert publish["if"] == "success()"
    assert publish["with"]["path"] == f"unified-public/{FILENAME}"
    assert publish["with"]["if-no-files-found"] == "error"
    gate = next(step for step in steps if "publish_receipt(" in step.get("run", ""))
    assert steps.index(gate) < steps.index(publish)
    assert "NICO_BOUND_STEPS_ACCEPTANCE_OUTCOME" in gate["run"]
    assert "NICO_BOUND_STEPS_PHASE1_AUDIT_OUTCOME" in gate["run"]


def test_unified_two_pass_entrypoint_consumes_only_the_source_receipt(tmp_path, monkeypatch):
    """Exercise the runner end to end with simulated browser transport and no source PDF files."""
    from contextlib import nullcontext
    from hashlib import sha256
    from types import SimpleNamespace

    from scripts.comprehensive_source_receipt_v1 import write_source_receipt
    from test_authenticated_consumer_release_gates_v1 import _load_proof_module
    from test_comprehensive_source_receipt_v1 import _inputs

    runner = _load_proof_module(monkeypatch, "completed_run_two_pass_acceptance_v1")
    producer = tmp_path / "producer"
    producer.mkdir()
    source, bindings = _inputs(producer)
    raw_proof = json.loads(source.read_bytes())
    bodies = {lang: Path(raw_proof[f"{key}_pdf_path"]).read_bytes() for lang, key in (("en", "english"), ("es-MX", "spanish"))}
    receipt = write_source_receipt(source, tmp_path / "source-archive", **bindings)
    for item in producer.iterdir():
        item.unlink()
    assert list(receipt.parent.iterdir()) == [receipt]

    browser = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(runner, "sync_playwright", lambda: nullcontext(SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_: browser))))
    captured = {}

    def install(_, *, source_proof_path, on_verified_pdf):
        assert source_proof_path == receipt
        captured["observe"] = on_verified_pdf

    def observe(_, args, handoff, *, pass_number, locale, verified_canonical_truth=None):
        digest = sha256(bodies[locale]).hexdigest()
        canonical = handoff["canonical_truth_sha256"]
        actions = []
        for _ in range(2):
            captured["observe"](handoff["run_id"], locale, bodies[locale])
            actions.append({
                "ui_review_pdf_network_path": f"/api/nico/assessment/comprehensive-run/{handoff['run_id']}/localized-report/{locale}/pdf",
                "ui_review_pdf_report_language": locale, "ui_review_pdf_download_sha256": digest,
                "ui_review_pdf_canonical_truth_sha256": canonical, "ui_review_pdf_actual_blob_bytes_verified": True,
                "ui_review_pdf_lifecycle_contract_verified": True, "ui_review_pdf_action_kind": "localized-draft-pending-approval",
            })
        return {
            "locale": locale, "run_id": handoff["run_id"], "commit_sha": handoff["assessed_commit_sha"],
            "observation": {"observed_seconds": 90, "pdf_ui_action_proofs": actions,
                            "markdown_action_proofs": [{"canonical_truth_sha256": canonical}] * 2,
                            "visible_pdf_action_count": 2, "pdf_ui_action_digests_stable": True},
            "canonical_truth": verified_canonical_truth or {"canonical_truth_sha256": canonical,
                "human_review_required": True, "client_delivery_allowed": False},
            "canonical_truth_reused_from_pass": None if pass_number == 1 else 1,
            "locale_round_trip": {"same_run_preserved": True, "same_commit_preserved": True},
            "network_activity_exact_run_bound": True, "professional_review_locale_preserved": True,
            "ui_review_pdf_download_sha256": digest,
        }

    monkeypatch.setattr(runner, "install_ui_pdf_download_proof", install)
    monkeypatch.setattr(runner, "_run_pass", observe)
    monkeypatch.setattr(runner, "_read_final_canonical", lambda _, run, **kw: (
        {"identity": {"run_id": run, "commit_sha": bindings["expected_assessed_commit"]}}, raw_proof["canonical_truth_sha256"],
    ))
    output, artifacts = tmp_path / "private" / "result.json", tmp_path / "private" / "artifacts"
    argv = ["--frontend-url", "https://fixture.invalid", "--source-receipt", str(receipt),
            "--output", str(output), "--artifact-dir", str(artifacts), "--screenshot-dir", str(tmp_path / "screens")]
    for key, value in bindings.items():
        argv.extend(["--" + key.replace("_", "-"), value])
    assert runner.main(argv) == 0
    assert (artifacts / "pass-2-comprehensive.pdf").read_bytes() == bodies["en"]
    assert json.loads(output.read_bytes())["passes_completed"] == 2
    assert list(receipt.parent.iterdir()) == [receipt]
