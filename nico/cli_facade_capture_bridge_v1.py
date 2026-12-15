"""Select the two original Git-bound CLI review inputs already in NICO capture.

This is a private preflight for the internal reviewer. It performs no fetch,
does not persist source, and is not called by the live collector or scorer.
"""
from __future__ import annotations

from nico.cli_facade_admission_v1 import _identity as _policy_identity
from nico.cli_facade_readers_v1 import read_cli_facade_pair
from nico.ordinary_architecture_receipt import valid_receipt
from nico.snapshot_execution_inputs import matches_tree, raw_input_record

_MAX_TEXT_BYTES = 8192
_FIELDS = ("run_id", "repository", "customer_id", "project_id", "snapshot_id")


def prepare_cli_reader_inputs(*, snapshot, protected_profile, receipt):
    """Return two bounded reader results, or abstain without modifying the run."""
    try:
        policy = _policy_identity()
        repo = snapshot["repository"]
        identity = {key: snapshot[key] for key in (*_FIELDS, "commit_sha", "tree_sha")}
        if (snapshot["status"] != "attached" or snapshot["provider"] != "github"
                or snapshot["provider_instance"] != "github.com" or not repo.isascii()
                or repo.casefold() != policy["repository"].casefold()
                or snapshot["commit_sha"] != policy["revision"] or snapshot["tree_sha"] != policy["tree"]
                or protected_profile["tree_sha"] != snapshot["tree_sha"]
                or protected_profile["inventory_complete"] is not True
                or not valid_receipt(receipt, identity) or receipt["status"] != "verified"):
            return None, None
        raw_files = []
        for path, pin in policy["blobs"].items():
            text = protected_profile["files"][path]
            if type(text) is not str or not 0 < len(text) <= _MAX_TEXT_BYTES:
                return None, None
            raw = text.encode("utf-8")
            if not 0 < len(raw) <= _MAX_TEXT_BYTES:
                return None, None
            actual = raw_input_record(raw)
            if (actual != protected_profile["raw_input_records"][path]
                    or actual["blob_sha"] != pin["git_oid"] or actual["sha256"] != pin["sha256"]
                    or not matches_tree(actual, protected_profile["raw_blob_inventory"][path])):
                return None, None
            raw_files.append(raw)
        contract_raw, facade_raw = raw_files
        return read_cli_facade_pair(contract_bytes=contract_raw, facade_bytes=facade_raw)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError, OverflowError):
        return None, None
