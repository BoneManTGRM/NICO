"""Publish only the typed handoff for a verified bilingual production fixture."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

if __package__:
    from . import comprehensive_production_run_handoff_v1 as handoffs
    from .nico_production_ci_fixture import fixture_identity
else:
    import comprehensive_production_run_handoff_v1 as handoffs
    from nico_production_ci_fixture import fixture_identity


SCHEMA = "nico.comprehensive-source-receipt.v1"
FILENAME = "spanish-comprehensive-receipt.json"
_MAX_BYTES = 4096
# These attestations become publishable only after the raw source passes the
# handoff verifier and the job's full fresh/recovery, exclusion and matrix gates.
_BOUNDARY = {
    "producer_start_request_count": 1,
    "same_run_bilingual_pdf_verified": True,
    "same_run_bilingual_assessment_rerun": False,
    "human_review_required": True,
    "human_review_completed": False,
    "approval_status": "pending_human_approval",
    "review_decision_absent": True,
    "approved_final_absent": True,
    "client_delivery_allowed": False,
    "delivery_status": "blocked",
    "delivery_authorization_absent": True,
    "approved_delivery_package_absent": True,
    "accepted_edition_absent": True,
}
_FORMATS = {
    "run_id": r"comprun_[0-9a-f]{32}",
    "release_sha": r"[0-9a-f]{40}",
    "proof_tool_sha": r"[0-9a-f]{40}",
    "source_workflow_run_id": r"[1-9][0-9]{0,19}",
    "source_workflow_run_attempt": r"[1-9][0-9]{0,9}",
    "canonical_truth_sha256": r"[0-9a-f]{64}",
    "private_proof_sha256": r"[0-9a-f]{64}",
    "english_pdf_sha256": r"[0-9a-f]{64}",
    "spanish_pdf_sha256": r"[0-9a-f]{64}",
}


def _validate(receipt: Any) -> dict[str, Any]:
    repository, assessed_commit, _ = fixture_identity()
    constants = {
        "artifact_schema": SCHEMA, "repository": repository,
        "assessed_commit_sha": assessed_commit, **_BOUNDARY,
    }
    fields = constants.keys() | _FORMATS.keys() | {"source_artifact_schema"}
    if not isinstance(receipt, dict) or receipt.keys() != fields:
        raise ValueError("unexpected_source_receipt_fields")
    for key, value in constants.items():
        if type(receipt[key]) is not type(value) or receipt[key] != value:
            raise ValueError(f"invalid_source_receipt_{key}")
    for key, pattern in _FORMATS.items():
        if not isinstance(receipt[key], str) or not re.fullmatch(pattern, receipt[key]):
            raise ValueError(f"invalid_source_receipt_{key}")
    if receipt["source_artifact_schema"] not in (handoffs.SOURCE_SCHEMA, handoffs.RECOVERED_SOURCE_SCHEMA):
        raise ValueError("invalid_source_receipt_producer")
    if receipt["english_pdf_sha256"] == receipt["spanish_pdf_sha256"]:
        raise ValueError("source_receipt_locales_not_distinct")
    return receipt


def _encoded(receipt: dict[str, Any]) -> bytes:
    return (json.dumps(receipt, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii")


def read_source_receipt(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("source_receipt_must_be_regular_file")
    with path.open("rb") as file:
        raw = file.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("source_receipt_too_large")
    receipt = _validate(json.loads(raw))
    # Extra content in duplicate JSON keys or noncanonical whitespace must
    # never be accepted by the publication step or an archive consumer.
    if raw != _encoded(receipt):
        raise ValueError("source_receipt_encoding_invalid")
    return receipt


def load_source_receipt(
    path: Path, *, expected_sha: str, repository: str, source_workflow_run_id: str,
    source_workflow_run_attempt: str, expected_proof_tool_sha: str,
    expected_assessed_commit: str | None = None,
) -> dict[str, Any]:
    receipt = read_source_receipt(path)
    bindings = {
        "release_sha": expected_sha, "repository": repository,
        "source_workflow_run_id": source_workflow_run_id,
        "source_workflow_run_attempt": source_workflow_run_attempt,
        "proof_tool_sha": expected_proof_tool_sha,
    }
    if expected_assessed_commit is not None:
        bindings["assessed_commit_sha"] = expected_assessed_commit
    for field, expected in bindings.items():
        if receipt[field] != expected:
            raise ValueError(f"source_receipt_{field}_mismatch")
    return {
        **receipt, "artifact_schema": handoffs.VERSION, "status": "validated",
        "source_proof_kind": (
            "fresh_producer" if receipt["source_artifact_schema"] == handoffs.SOURCE_SCHEMA
            else "existing_run_recovery"
        ),
        "source_proof_path": path.as_posix(),
        "source_proof_sha256": hashlib.sha256(_encoded(receipt)).hexdigest(),
        "source_binding": f"{source_workflow_run_id}:{source_workflow_run_attempt}",
        "terminal_phase": handoffs.SPANISH_PENDING_DRAFT,
        "terminal_commit_sha": receipt["assessed_commit_sha"],
    }


def write_source_receipt(
    proof_path: Path, output_dir: Path, *, expected_sha: str, repository: str,
    source_workflow_run_id: str, source_workflow_run_attempt: str,
    expected_proof_tool_sha: str, expected_assessed_commit: str,
) -> Path:
    bindings = dict(
        expected_sha=expected_sha, repository=repository,
        source_workflow_run_id=source_workflow_run_id,
        source_workflow_run_attempt=source_workflow_run_attempt,
        expected_proof_tool_sha=expected_proof_tool_sha,
        expected_assessed_commit=expected_assessed_commit,
    )
    handoff = handoffs.load_source_proof(proof_path, **bindings)
    raw = proof_path.read_bytes()
    proof = json.loads(raw)
    if (proof.get("artifact_schema") not in (handoffs.SOURCE_SCHEMA, handoffs.RECOVERED_SOURCE_SCHEMA)
            or hashlib.sha256(raw).hexdigest() != handoff["source_proof_sha256"]
            or handoff["terminal_phase"] != handoffs.SPANISH_PENDING_DRAFT):
        raise ValueError("invalid_private_source_proof")

    receipt = {
        "artifact_schema": SCHEMA, "private_proof_sha256": handoff["source_proof_sha256"],
        "proof_tool_sha": expected_proof_tool_sha,
        **{key: handoff[key] for key in (
            "run_id", "release_sha", "repository", "assessed_commit_sha",
            "source_workflow_run_id", "source_workflow_run_attempt",
            "canonical_truth_sha256", "source_artifact_schema", *_BOUNDARY,
        )},
    }
    for locale, prefix in (("en", "english"), ("es-MX", "spanish")):
        filename = f"nico-comprehensive-{locale}-automated-draft-pending-human-approval.pdf"
        pdf = proof_path.parent / filename
        if Path(proof[f"{prefix}_pdf_path"]).name != filename or pdf.is_symlink() or not pdf.is_file():
            raise ValueError("unexpected_private_pdf_path")
        with pdf.open("rb") as file:
            if file.read(5) != b"%PDF-" or pdf.stat().st_size <= 1000:
                raise ValueError("invalid_private_pdf")
            file.seek(0)
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if digest != proof[f"{prefix}_pdf_sha256"]:
            raise ValueError("private_pdf_digest_mismatch")
        receipt[f"{prefix}_pdf_sha256"] = digest
    encoded = _encoded(_validate(receipt))
    output_dir.mkdir(mode=0o700, exist_ok=False)
    path = output_dir / FILENAME
    with path.open("xb") as file:
        file.write(encoded)
    load_source_receipt(path, **bindings)
    return path
