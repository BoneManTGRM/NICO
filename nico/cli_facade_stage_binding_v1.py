"""Private, pure join of fresh CLI reader results and a protected stage witness.

Only a server reader may supply the witness and direct replay outputs. No live
lookup, mutation, approval, score, publication, or cross-revision carryover.
"""
from __future__ import annotations

import hashlib
import json

from nico.cli_facade_admission_v1 import admit_cli_facade_imports
from nico.ordinary_architecture_receipt import evaluation_input, valid_receipt
from nico.source_function_witness_v1 import _RepositoryWitness, _repository_binding

VERSION = "nico.cli-facade-stage-binding.v1"
_STAGE = "repository_and_delivery_evidence"
_SNAPSHOT = "immutable_repository_snapshot"


def _digest(value: dict) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def bind_cli_facade_stage(*, context: dict, witness: object, ast_replay: dict, token_replay: dict) -> dict:
    """Require load_witness(..., for_scoring=True), never a supplied checksum."""
    unknown = {"version": VERSION, "score_effect": "none", "status": "unknown"}
    if type(witness) is not _RepositoryWitness:
        return unknown
    try:
        proof = admit_cli_facade_imports(ast_replay=ast_replay, token_replay=token_replay)
        if proof["status"] != "source_match":
            return unknown
        stages = context["prior_stage_results"]
        repo = stages[_STAGE]["repository_evidence"]
        if witness.binding != _repository_binding(context, repo):
            return unknown
        for name in (_SNAPSHOT, _STAGE):
            stage = stages[name]
            if (stage["status"] != "complete" or stage["stage_id"] != name
                    or any(stage[k] != context[k] for k in ("run_id", "repository", "commit_sha", "evidence_ledger_id"))):
                return unknown
        snapshot = stages[_SNAPSHOT]["snapshot"]
        identity = {k: snapshot[k] for k in ("run_id", "customer_id", "project_id", "snapshot_id",
                                             "repository", "commit_sha", "tree_sha")}
        receipt = repo["architecture_receipt"]
        if (not valid_receipt(receipt, identity) or receipt["status"] != "verified"
                or snapshot["status"] != "attached" or repo["status"] != "attached"
                or repo["idempotent_reuse"] is not False
                or any(type(v) is not str or not v.strip() for v in (context["evidence_ledger_id"], repo["evidence_id"]))
                or any(context[k] != identity[k] for k in ("run_id", "customer_id", "project_id", "repository", "commit_sha"))
                or any(repo[k] != identity[k] for k in ("run_id", "customer_id", "project_id", "repository", "snapshot_id"))
                or any(k in repo and repo[k] != context[k] for k in ("commit_sha", "evidence_ledger_id"))
                or repo["snapshot_commit_sha"] != identity["commit_sha"]
                or repo["snapshot_tree_sha"] != identity["tree_sha"]
                or snapshot.get("provider") != "github" or snapshot.get("provider_instance") != "github.com"
                or not identity["repository"].isascii()
                or identity["repository"].casefold() != proof["repository"].casefold()
                or identity["commit_sha"] != proof["revision"] or identity["tree_sha"] != proof["tree"]):
            return unknown

        # Recompute the private observation and membership digests. The protected
        # witness pins the receipt, not every row in the supplied observation.
        projection = evaluation_input(receipt, repo, context)
        if projection is None:
            return unknown
        for path, blob in proof["blobs"].items():
            module = projection["source_modules"][path]
            if module["language"] != "python" or module["sha256"] != blob["sha256"]:
                return unknown
        # The observer emits one interaction per imported name; these readers
        # count import statements. Compare unique statement sites, not aliases.
        expected = {(row["module"], row["observed_import_lines"][0]) for row in proof["observations"]}
        bases = {base for base, _ in expected}
        source = repo["architecture_evidence"]["source_observation"]
        observed = {(row["target"], row["evidence"]["line"]) for row in source["interactions"]
                    if row["source"] == "nico/cli.py" and row["kind"] == "import" and row["target"] in bases}
        if observed != expected:
            return unknown
        payload = {
            **unknown, "status": "source_match", "scope": proof["scope"], "stage_id": _STAGE,
            "run_id": identity["run_id"], "commit_sha": identity["commit_sha"], "tree_sha": identity["tree_sha"],
            "identity_sha256": _digest({**identity, "evidence_id": repo["evidence_id"],
                                         "evidence_ledger_id": context["evidence_ledger_id"]}),
            "receipt_sha256": receipt["digest"], "observation_sha256": receipt["facts"]["observation_sha256"],
            "admission_sha256": _digest(proof),
        }
        return {**payload, "binding_sha256": _digest(payload)}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError, IndexError):
        return unknown
