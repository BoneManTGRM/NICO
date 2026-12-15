"""Compact, server-internal capture proposal for the NICO-only CLI source proof.

This is deliberately not persisted by callers following the normal UI/provider
JSON path. A trusted stage committer must check it against the exact result.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re

from nico.cli_facade_admission_v1 import admit_cli_facade_imports
from nico.cli_facade_capture_bridge_v1 import prepare_cli_reader_inputs

VERSION = "nico.cli-facade-capture-proposal.v1"
_SCOPE_FIELDS = ("run_id", "repository", "commit_sha", "tree_sha", "customer_id", "project_id", "snapshot_id")
_TOKEN = object()


def _digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
                          .encode()).hexdigest()


@dataclass(frozen=True)
class _Capture:
    scope: tuple[str, ...]
    ledger_id: str
    parent_revision: int
    parent_integrity_sha256: str
    receipt_sha256: str
    readback_sha256: str
    _authority: object


def _parent_pin(parent):
    revision = parent["revision"]
    integrity = parent["integrity_sha256"]
    if (type(revision) is not int or not 0 <= revision < 2**63 or type(integrity) is not str
            or re.fullmatch("[0-9a-f]{64}", integrity) is None or not integrity.strip("0")):
        raise ValueError("unverified stage parent")
    return revision, integrity


def propose_at_capture(*, snapshot, protected_profile, receipt, ledger_id, parent):
    """Build private compact material while verified original bytes exist."""
    try:
        if type(ledger_id) is not str or not 0 < len(ledger_id) <= 512 or not ledger_id.strip():
            return None
        left, right = prepare_cli_reader_inputs(
            snapshot=snapshot, protected_profile=protected_profile, receipt=receipt,
        )
        proof = admit_cli_facade_imports(ast_replay=left, token_replay=right)
        if proof["status"] != "source_match" or proof["score_effect"] != "none":
            return None
        scope = tuple(snapshot[k] for k in _SCOPE_FIELDS)
        if not all(type(v) is str and 0 < len(v) <= 512 and v.strip() for v in scope):
            return None
        revision, integrity = _parent_pin(parent)
        if (any(parent["identity"][k] != snapshot[k] for k in (
                    "run_id", "repository", "commit_sha", "customer_id", "project_id",
                )) or parent["identity"]["evidence_ledger_id"] != ledger_id):
            return None
        return _Capture(scope, ledger_id, revision, integrity, receipt["digest"], _digest(proof), _TOKEN)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        return None


def projection_for_parent_commit(proposal, *, snapshot, result, ledger_id, parent):
    """Join a fresh internal proposal to the exact candidate repository stage.

    The caller owns request authority, stage lease and compare-and-save. Never
    accept proposal data as a dict. This join alone neither proves persistence
    nor permits public reports, scoring, or release.
    """
    if type(proposal) is not _Capture or proposal._authority is not _TOKEN:
        return None
    try:
        if (_parent_pin(parent) != (proposal.parent_revision, proposal.parent_integrity_sha256)
                or any(parent["identity"][k] != snapshot[k] for k in (
                    "run_id", "repository", "commit_sha", "customer_id", "project_id",
                ))
                or parent["identity"]["evidence_ledger_id"] != ledger_id
                or tuple(snapshot[k] for k in _SCOPE_FIELDS) != proposal.scope
                or ledger_id != proposal.ledger_id
                or result["stage_id"] != "repository_and_delivery_evidence"
                or result["status"] != "complete"
                or any(result[k] != snapshot[k] for k in ("repository", "run_id", "commit_sha"))
                or result["evidence_ledger_id"] != ledger_id):
            return None
        repository = result["repository_evidence"]
        receipt = repository["architecture_receipt"]
        expected = dict(zip(_SCOPE_FIELDS, proposal.scope, strict=True))
        if (repository["status"] != "attached" or repository["idempotent_reuse"] is not False
                or any(repository[k] != expected[k] for k in (
                    "run_id", "repository", "customer_id", "project_id", "snapshot_id",
                ))
                or repository["snapshot_commit_sha"] != expected["commit_sha"]
                or repository["snapshot_tree_sha"] != expected["tree_sha"]
                or receipt["identity"] != expected or receipt["status"] != "verified"
                or receipt["digest"] != proposal.receipt_sha256
                or _digest({k: v for k, v in receipt.items() if k != "digest"}) != proposal.receipt_sha256):
            return None
        out = {"version": VERSION, "status": "source_match", "score_effect": "none",
               "scope_sha256": _digest({**expected, "evidence_ledger_id": ledger_id}),
               "receipt_sha256": proposal.receipt_sha256, "readback_sha256": proposal.readback_sha256,
               "parent_revision": proposal.parent_revision,
               "parent_integrity_sha256": proposal.parent_integrity_sha256}
        return {**out, "projection_sha256": _digest(out)}
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        return None
