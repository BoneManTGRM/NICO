"""Exercise the synthetic PDF jobs' receipt boundary without publishing artifacts."""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from pypdf import PdfWriter
import yaml

from scripts import phase9_pr_pdf_receipt as receipts


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
COMPREHENSIVE = "phase9-comprehensive-production-proof"
SPANISH = "phase9-synthetic-spanish-pdf"


def definition(name):
    return yaml.safe_load((WORKFLOWS / (name + ".yml")).read_text())


@pytest.mark.parametrize("name,events", [
    (COMPREHENSIVE, {"pull_request", "push", "workflow_dispatch"}),
    (SPANISH, {"pull_request", "workflow_dispatch"}),
])
def test_all_event_routes_upload_only_receipts(name, events):
    workflow = definition(name)
    assert set(workflow[True]) == events
    steps = next(iter(workflow["jobs"].values()))["steps"]
    uploads = [step for step in steps if "actions/upload-artifact@" in step.get("uses", "")]
    assert len(uploads) == (1 if name == COMPREHENSIVE else 3)
    for step in uploads:
        fields = step["with"]
        assert fields["if-no-files-found"] == "error"
        assert fields["retention-days"] == 7
        assert fields["path"].startswith("${{ runner.temp }}/phase9-")
        assert fields["path"].endswith("/check.json")
        assert fields["name"].endswith("-${{ github.run_id }}-${{ github.run_attempt }}")
    assert "if" not in uploads[0]  # also required on manual runs / main push
    if name == SPANISH:
        for step in uploads[1:]:
            assert "github.event_name == 'pull_request'" in step["if"]
            assert "github.event.pull_request.head.repo.full_name == github.repository" in step["if"]


def test_comprehensive_proof_verifies_bytes_before_emitting_receipt(tmp_path):
    steps = next(iter(definition(COMPREHENSIVE)["jobs"].values()))["steps"]
    commands = {step["name"]: step.get("run") for step in steps}
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    env = dict(os.environ, PHASE9_REVISION=revision, GITHUB_RUN_ID="222",
               GITHUB_REPOSITORY="BoneManTGRM/NICO", RUNNER_TEMP=str(tmp_path),
               PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
               PYTHONPATH=str(ROOT))
    def execute(step):
        return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", commands[step]],
                              env=env, cwd=tmp_path, capture_output=True)

    execute("Generate synthetic package on the runner").check_returncode()
    proofdir = tmp_path / "phase9-comprehensive-proof"
    proof = json.loads((proofdir / "proof-summary.json").read_bytes())
    pdf = proofdir / "package" / proof["retained_artifacts"]["comprehensive_pdf"]["filename"]
    verified_bytes = pdf.read_bytes()
    pdf.write_bytes(verified_bytes + b"incorrect")
    rejected = execute("Verify proof package")
    assert rejected.returncode != 0
    assert b"incorrect" not in rejected.stderr
    receipt = tmp_path / "phase9-comprehensive-receipt" / "check.json"
    assert not receipt.exists()
    pdf.write_bytes(verified_bytes)
    execute("Verify proof package").check_returncode()
    assert json.loads(receipt.read_bytes()) == {
        "schema": "nico.synthetic-comprehensive-check.v1", "revision": revision,
        "sha256": hashlib.sha256(verified_bytes).hexdigest(), "size_bytes": len(verified_bytes),
        "pages": proof["pdf_page_count"], "approval_pending": True, "delivery_blocked": True,
    }


@pytest.mark.parametrize("group", receipts.GROUPS)
def test_retained_pdfs_match_verified_sidecar_before_upload(tmp_path, monkeypatch, group):
    monkeypatch.chdir(tmp_path)
    for name, value in {"RUNNER_TEMP": str(tmp_path), "GITHUB_RUN_ID": "77",
                        "GITHUB_RUN_ATTEMPT": "2", "GITHUB_REPOSITORY": "BoneManTGRM/NICO"}.items():
        monkeypatch.setenv(name, value)
    revision = "a" * 40
    folder, names = receipts.GROUPS[group]
    root = Path(folder)
    root.mkdir()
    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    stream = io.BytesIO()
    writer.write(stream)
    pdf = stream.getvalue()
    digest = hashlib.sha256(pdf).hexdigest()
    for name in names:
        (root / name).write_bytes(pdf)
    if group == "spanish":
        proof = dict(schema="nico.phase9.synthetic-spanish-pdf-proof.v1", checkout_sha=revision,
                     workflow_run_id="77", workflow_run_attempt="2", repository="BoneManTGRM/NICO",
                     report_language="es-MX", synthetic_fixture=True, client_delivery_allowed=False,
                     report_finality="automated_draft", pdf_sha256=digest, pdf_pages=1,
                     pdf_size_bytes=len(pdf))
        (root / "build-proof.json").write_text(json.dumps(proof))
    elif group == "parity":
        rows = {Path(n).stem: dict(pdf_sha256=digest, length_bytes=len(pdf), page_count=1) for n in names}
        (root / "receipt.json").write_text(json.dumps(dict(schema="nico.owned-parity-pdf-proof.v1", fixtures=rows)))
    else:
        for name in names:
            proof = dict(checkout_sha=revision, locale=Path(name).stem, pdf_sha256=digest,
                         pdf_size_bytes=len(pdf), pages=1)
            (root / Path(name).with_suffix(".json")).write_text(json.dumps(proof))
    measured = root / names[-1]
    measured.write_bytes(pdf + b"\n")
    with pytest.raises(ValueError, match="differs"):
        receipts.emit(group, revision)
    receipt = tmp_path / ("phase9-pr-receipt-" + group) / "check.json"
    assert not receipt.exists()
    measured.write_bytes(pdf)
    receipts.emit(group, revision)
    assert json.loads(receipt.read_bytes()) == dict(schema="nico.synthetic-pr-pdf.v1", revision=revision,
        fixtures=[dict(fixture=n, pages=1, bytes=len(pdf), sha256=digest) for n in names])
