import hashlib
import json
from pathlib import Path

import pytest

from scripts import comprehensive_source_receipt_v1 as receipts
from scripts.comprehensive_production_run_handoff_v1 import SPANISH_PENDING_DRAFT
from scripts.nico_production_ci_fixture import fixture_identity
from test_comprehensive_production_run_handoff_v1 import _proof, _recovered_proof


def _inputs(tmp_path: Path, *, recovered: bool = False):
    proof = _recovered_proof() if recovered else _proof()
    repository, assessed, _ = fixture_identity()
    run = "comprun_" + "f" * 32
    proof.update(repository=repository, assessed_commit_sha=assessed, run_id=run)
    proof["terminal"].update(run_id=run, commit_sha=assessed, phase=SPANISH_PENDING_DRAFT,
                             report=SPANISH_PENDING_DRAFT, review="Revisión interna requerida")
    if recovered:
        for name in ("initial_canonical_state", "terminal_canonical_state"):
            proof[name].update(run_id=run, commit_sha=assessed, repository=repository)
    for locale, prefix in (("en", "english"), ("es-MX", "spanish")):
        private = tmp_path / f"nico-comprehensive-{locale}-automated-draft-pending-human-approval.pdf"
        pdf_bytes = b"%PDF-1.7 " + locale.encode() + b" fixture content" * 90
        private.write_bytes(pdf_bytes)
        proof[f"{prefix}_pdf_path"] = str(private)
        proof[f"{prefix}_pdf_sha256"] = hashlib.sha256(pdf_bytes).hexdigest()
    proof["private_log"] = "sentinel-private-content"
    proof["record"] = {"full_report": proof["private_log"]}
    path = tmp_path / "source.json"
    path.write_text(json.dumps(proof))
    return path, dict(
        expected_sha=proof["expected_sha"], repository=repository, expected_assessed_commit=assessed,
        expected_proof_tool_sha=proof.get("proof_tool_sha", proof["expected_sha"]),
        source_workflow_run_id=proof["source_workflow_run_id"],
        source_workflow_run_attempt=proof["source_workflow_run_attempt"],
    )


@pytest.mark.parametrize("recovered", [False, True])
def test_only_typed_source_receipt_leaves_job(tmp_path, recovered):
    source, bindings = _inputs(tmp_path, recovered=recovered)
    for name in ("export.zip", "report.json", "results.png", "raw.log"):
        (tmp_path / name).write_bytes(b"sentinel-private-content")
    directory = tmp_path / "public"
    out = receipts.write_source_receipt(source, directory, **bindings)
    assert list(directory.iterdir()) == [out]
    assert out.name == receipts.FILENAME and out.stat().st_size < 4096
    raw = out.read_bytes()
    assert b"sentinel-private-content" not in raw and b"%PDF" not in raw
    handoff = receipts.load_source_receipt(out, **bindings)
    assert handoff["source_proof_sha256"] == hashlib.sha256(raw).hexdigest()
    assert handoff["private_proof_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    proof = json.loads(source.read_bytes())
    for key in ("run_id", "english_pdf_sha256", "spanish_pdf_sha256", "assessed_commit_sha"):
        assert handoff[key] == proof[key]
    assert handoff["source_proof_kind"] == ("existing_run_recovery" if recovered else "fresh_producer")
    assert handoff["client_delivery_allowed"] is False


@pytest.mark.parametrize("key", [
    "expected_sha", "repository", "source_workflow_run_id", "source_workflow_run_attempt",
    "expected_proof_tool_sha", "expected_assessed_commit",
])
def test_external_bindings_required(tmp_path, key):
    source, bindings = _inputs(tmp_path)
    out = receipts.write_source_receipt(source, tmp_path / "public", **bindings)
    with pytest.raises(ValueError, match="mismatch"):
        receipts.load_source_receipt(out, **{**bindings, key: "another"})


@pytest.mark.parametrize("key,value", [
    ("report", {"body": "private"}), ("run_id", "comprun_bad"), ("english_pdf_sha256", "not a digest"),
    ("source_workflow_run_id", "123\nprivate"), ("producer_start_request_count", True),
    ("accepted_edition_absent", 1), ("human_review_completed", True), ("client_delivery_allowed", True),
    ("repository", "some/other-fixture"),
])
def test_malformed_or_unexpected_receipt_fields_fail_closed(tmp_path, key, value):
    source, bindings = _inputs(tmp_path)
    out = receipts.write_source_receipt(source, tmp_path / "public", **bindings)
    receipt = json.loads(out.read_bytes())
    receipt[key] = value
    out.write_bytes(receipts._encoded(receipt))
    with pytest.raises(ValueError):
        receipts.read_source_receipt(out)


@pytest.mark.parametrize("damage", ["proof_status", "pdf_bytes", "pdf_symlink", "review_decision", "duplicate_intake"])
def test_failed_proof_cannot_stage_anything(tmp_path, damage):
    source, bindings = _inputs(tmp_path)
    proof = json.loads(source.read_bytes())
    pdf = Path(proof["english_pdf_path"])
    if damage == "pdf_bytes":
        pdf.write_bytes(pdf.read_bytes() + b"changed")
    elif damage == "pdf_symlink":
        pdf.rename(tmp_path / "private")
        pdf.symlink_to(tmp_path / "private")
    else:
        key, value = {"proof_status": ("status", "failed"), "review_decision": ("review_decision", {}),
                      "duplicate_intake": ("start_request_count", 2)}[damage]
        proof[key] = value
    source.write_text(json.dumps(proof))
    public = tmp_path / "public"
    with pytest.raises(ValueError):
        receipts.write_source_receipt(source, public, **bindings)
    assert not public.exists()


def test_stale_staging_and_json_with_concealed_extra_bytes_are_refused(tmp_path):
    source, bindings = _inputs(tmp_path)
    public = tmp_path / "public"
    out = receipts.write_source_receipt(source, public, **bindings)
    (public / "another.pdf").write_bytes(b"private")
    with pytest.raises(FileExistsError):
        receipts.write_source_receipt(source, public, **bindings)
    raw = out.read_bytes()
    out.write_bytes(b'{"artifact_schema":"private",' + raw[1:])
    with pytest.raises(ValueError, match="encoding"):
        receipts.read_source_receipt(out)
    out.write_bytes(raw + b" " * 5000)
    with pytest.raises(ValueError, match="too_large"):
        receipts.read_source_receipt(out)
