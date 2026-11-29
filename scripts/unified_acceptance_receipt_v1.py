"""Public receipt for the job-private two-pass acceptance and candidate audit."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

if __package__:
    from .nico_production_ci_fixture import fixture_identity
else:
    from nico_production_ci_fixture import fixture_identity


FILENAME = "unified-acceptance-receipt.json"
_FIXED = {
    "artifact_schema": "nico.unified-acceptance-receipt.v1",
    "status": "passed",
    "passes_completed": 2,
    "human_review_required": True,
    "human_review_completed": False,
    "approval_status": "pending_human_approval",
    "client_delivery_allowed": False,
}
_IDENTITIES = {
    "release_sha": r"[0-9a-f]{40}",
    "run_id": r"comprun_[0-9a-f]{32}",
    **dict.fromkeys(("source_workflow_run_id", "source_workflow_run_attempt", "workflow_run_id", "workflow_run_attempt"), r"[1-9][0-9]{0,19}"),
    **dict.fromkeys(("source_receipt_sha256", "canonical_truth_sha256", "english_pdf_sha256", "spanish_pdf_sha256", "candidate_register_sha256"), r"[0-9a-f]{64}"),
}


def validate_receipt(value: dict[str, Any]) -> dict[str, Any]:
    repository, commit, _ = fixture_identity()
    fixed = {**_FIXED, "repository": repository, "assessed_commit_sha": commit}
    if not isinstance(value, dict) or set(value) != fixed.keys() | _IDENTITIES.keys():
        raise ValueError("invalid unified receipt fields")
    for key, expected in fixed.items():
        if type(value[key]) is not type(expected) or value[key] != expected:
            raise ValueError("invalid unified receipt scope or boundary")
    for key, pattern in _IDENTITIES.items():
        if not isinstance(value[key], str) or not re.fullmatch(pattern, value[key]):
            raise ValueError("invalid unified receipt identity")
    if value["english_pdf_sha256"] == value["spanish_pdf_sha256"]:
        raise ValueError("unified receipt language digests must differ")
    return value


def _encoded(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def decode_receipt(raw: bytes) -> dict[str, Any]:
    if len(raw) > 4096:
        raise ValueError("unified receipt too large")
    receipt = validate_receipt(json.loads(raw))
    if raw != _encoded(receipt):
        raise ValueError("unified receipt encoding invalid")
    return receipt


def read_receipt(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("invalid unified receipt file")
    return decode_receipt(path.read_bytes())


def publish_receipt(
    directory: Path, acceptance: dict, handoff: dict, audit: dict, release: dict, *,
    workflow_run_id: str, workflow_run_attempt: str,
) -> None:
    """Project already-checked evidence into a closed, size-bounded public file."""
    if not (
        acceptance["status"] == audit["status"] == release["status"] == "passed"
        and handoff["release_sha"] == acceptance["expected_deployed_sha"] == release["expected_sha"]
        and handoff["assessed_commit_sha"] == acceptance["assessed_commit_sha"] == audit["commit_sha"]
        and handoff["repository"] == acceptance["repository"]
        and acceptance["unique_run_ids"] == [handoff["run_id"]]
        and handoff["source_proof_sha256"] == acceptance["source_proof_sha256"]
        and handoff["source_workflow_run_id"] == acceptance["source_workflow_run_id"]
        and handoff["source_workflow_run_attempt"] == acceptance["source_workflow_run_attempt"]
        and handoff["canonical_truth_sha256"] == acceptance["canonical_truth_sha256"]
        and handoff["english_pdf_sha256"] == acceptance["retained_english_pdf"]["sha256"]
        and audit["candidate_register_sha256_expected"] == audit["candidate_register_sha256_observed"]
        and acceptance["passes_completed"] == acceptance["passes_required"] == 2
        and acceptance["proof"]["same_immutable_completed_run"] is True
        and acceptance["proof"]["phase1_binder_pdf_retained"] is True
        and handoff["human_review_required"] is True and handoff["human_review_completed"] is False
        and handoff["approval_status"] == "pending_human_approval" and handoff["client_delivery_allowed"] is False
    ):
        raise ValueError("unified receipt evidence mismatch")
    runs = acceptance["runs"]
    if len(runs) != 2 or [run["locale"] for run in runs] != ["es-MX", "en"]:
        raise ValueError("unified browser pass languages invalid")
    for run, digest in zip(runs, (handoff["spanish_pdf_sha256"], handoff["english_pdf_sha256"])):
        actions = run["observation"]["pdf_ui_action_proofs"]
        if len(actions) != 2 or any(action["ui_review_pdf_download_sha256"] != digest for action in actions):
            raise ValueError("unified browser pass digest mismatch")

    value = validate_receipt({
        **_FIXED,
        **{key: handoff[key] for key in (
            "release_sha", "assessed_commit_sha", "repository", "run_id", "source_workflow_run_id",
            "source_workflow_run_attempt", "canonical_truth_sha256", "english_pdf_sha256", "spanish_pdf_sha256",
        )},
        "source_receipt_sha256": handoff["source_proof_sha256"],
        "candidate_register_sha256": audit["candidate_register_sha256_observed"],
        "workflow_run_id": workflow_run_id,
        "workflow_run_attempt": workflow_run_attempt,
    })
    # The caller uploads exactly this one filename only after successful validation.
    directory.mkdir(mode=0o700, exist_ok=False)
    path = directory / FILENAME
    with path.open("xb") as output:
        output.write(_encoded(value))
    read_receipt(path)
