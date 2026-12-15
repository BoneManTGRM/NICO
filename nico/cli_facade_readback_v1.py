"""Optional private same-process post-CAS readback. Not a report or approval.

Inputs come from the authorized server caller: real store, exact scope, original
running parent, and a live independently held capture, never requester JSON.
The offline manifest cannot establish an assessment or replay the capture.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib

from nico.cli_facade_admission_v1 import _identity, _REQUIRED
from nico.cli_facade_capture_proposal_v1 import _Capture, _TOKEN, projection_for_parent_commit
from nico.comprehensive_run_record import validate_comprehensive_run_record
from nico.comprehensive_run_store import ComprehensiveRunStore, _decode_run_payload
from nico.exact_source_python_measurement_v1 import RunBinding
from nico.ordinary_architecture_receipt import evaluation_input, valid_receipt
from nico.ordinary_committed_coverage_readback_v1 import committed_ordinary_coverage
from nico.ordinary_coverage_stage_commit_v1 import STAGE, STAGE_COMMIT_KEY
from nico.ordinary_requester_capture_lease_v1 import _owns_claim

KEY = "ordinary_cli_facade_proof_v1"
_SNAPSHOT = "immutable_repository_snapshot"
_FIELDS = ("run_id", "customer_id", "project_id", "repository", "commit_sha", "evidence_ledger_id")


@dataclass(frozen=True, slots=True)
class CliSourceReadback:
    run_id: str
    committed_revision: int
    projection_sha256: str
    receipt_sha256: str
    readback_sha256: str


def read_committed_cli_source(*, store: ComprehensiveRunStore, trusted_scope: RunBinding,
                              parent: dict, expected_capture: _Capture) -> CliSourceReadback | None:
    """Return None on any absence or uncertainty; a stored digest cannot self-authorize."""
    if (not isinstance(store, ComprehensiveRunStore) or type(trusted_scope) is not RunBinding
            or type(expected_capture) is not _Capture or expected_capture._authority is not _TOKEN):
        return None

    def consume(row, restore):
        # Never initialize legacy commitments. Validate the one joined row
        # before restore, which can normalize old projection metadata.
        if row[1] is None or row[2] is None:
            return None
        payload = _decode_run_payload(row[0])
        if validate_comprehensive_run_record(payload)["status"] != "valid":
            return None
        columns = [getattr(trusted_scope, k) for k in _FIELDS]
        columns.extend(payload[k] for k in ("status", "revision", "terminal", "integrity_sha256", "updated_at"))
        if list(row[3:]) != columns:
            return None
        record = restore()
        if (record["integrity_sha256"] != payload["integrity_sha256"]
                or committed_ordinary_coverage(record, trusted_scope=trusted_scope) is None):
            return None
        stages = record["stage_results"]
        stage = stages[STAGE]
        cover = stage[STAGE_COMMIT_KEY]
        snapshot = stages[_SNAPSHOT]["snapshot"]
        policy = _identity()
        if (_SNAPSHOT not in record["completed_stages"] or stages[_SNAPSHOT]["status"] != "complete"
                or stages[_SNAPSHOT]["stage_id"] != _SNAPSHOT
                or any(stages[_SNAPSHOT][k] != getattr(trusted_scope, k)
                       for k in ("run_id", "repository", "commit_sha", "evidence_ledger_id"))
                or not trusted_scope.repository.isascii()
                or trusted_scope.repository.casefold() != policy["repository"].casefold()
                or trusted_scope.commit_sha != policy["revision"] or trusted_scope.snapshot_tree_sha != policy["tree"]
                or snapshot != parent["stage_results"][_SNAPSHOT]["snapshot"]
                or parent["revision"] != cover["parent_claim_revision"]
                or parent["integrity_sha256"] != cover["parent_claim_integrity_sha256"]
                or record["revision"] != cover["committed_stage_revision"]):
            return None
        ticket = parent["stage_results"][STAGE]["stage_execution"]["lease_id"]
        if (not ticket or not _owns_claim(parent, ticket_id=ticket, binding=trusted_scope)
                or hashlib.sha256(ticket.encode("ascii")).hexdigest() != cover["parent_ticket_sha256"]):
            return None
        expected = projection_for_parent_commit(
            expected_capture, snapshot=snapshot, result=stage, ledger_id=trusted_scope.evidence_ledger_id,
            parent=parent,
        )
        stored = record.get(KEY)
        if (expected is None or type(stored) is not dict or type(stored.get("parent_revision")) is not int
                or stored != expected):
            return None

        repo = stage["repository_evidence"]
        receipt = repo["architecture_receipt"]
        identity = {k: snapshot[k] for k in (*_FIELDS[:-1], "snapshot_id", "tree_sha")}
        if (not valid_receipt(receipt, identity) or not repo.get("evidence_id")
                or any(k in repo and repo[k] != getattr(trusted_scope, k) for k in ("commit_sha", "evidence_ledger_id"))):
            return None
        projected = evaluation_input(receipt, repo, {**record["identity"], "prior_stage_results": stages})
        if projected is None:
            return None
        for path, pin in policy["blobs"].items():
            module = projected["source_modules"][path]
            if module["language"] != "python" or module["sha256"] != pin["sha256"]:
                return None
        sites = {(literal.split()[1], site) for _, site, literal in _REQUIRED}
        bases = {base for base, _ in sites}
        rows = repo["architecture_evidence"]["source_observation"]["interactions"]
        observed = {(entry["target"], entry["evidence"]["line"]) for entry in rows
                    if entry["source"] == "nico/cli.py" and entry["kind"] == "import" and entry["target"] in bases}
        if observed != sites:
            return None
        return CliSourceReadback(trusted_scope.run_id, record["revision"], expected["projection_sha256"],
                                 expected["receipt_sha256"], expected["readback_sha256"])

    try:
        if (type(parent) is not dict or validate_comprehensive_run_record(parent)["status"] != "valid"
                or type(parent["revision"]) is not int or parent["revision"] != expected_capture.parent_revision
                or parent["integrity_sha256"] != expected_capture.parent_integrity_sha256):
            return None
        return store._consume_read_snapshot(trusted_scope.run_id, consume)
    except Exception:
        # No witness on storage, commitment, or projection failure.
        return None
