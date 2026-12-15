"""One internal, non-scoring configuration observation for a reviewed NICO tree."""
from __future__ import annotations

import hashlib
import json
import re

from nico import ordinary_workflow_receipt as workflows

# Identical to the offline source observation from replay_nico_ci_capacity_config.
# A new target revision needs separate review; never follow a branch or fetch.
_COMMIT = "3651e708d577bd935381ecfa955af41b23ce75df"
_TREE = "3c05b2192f3594970237e0ecf2adaf5cbf226ac0"
_PATH = ".github/workflows/nico-ci.yml"
_BLOB = "84ebf237add5880227c403dc921ea1ba20486bcc"
_SHA256 = "f78ebeff836033d681ded4cf62066f78a9ac5711c80789b669d3035ea2f47b09"
_SIZE = 26_098


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def review_nico_ci_shape(*, identity, ledger_id, receipt, entries, raw, provider, provider_instance):
    """Caller supplies trusted GitHub capture inputs before workflow bytes clear.

    Never accept these objects from a requester. The digest binds an observation
    within its protected stage; it does not authenticate standalone evidence.
    Return None for absent, ambiguous, or unreviewed scope.
    """
    try:
        if (provider != "github" or provider_instance != "github.com"
                or type(ledger_id) is not str or not ledger_id.strip() or len(ledger_id) > 512
                or not workflows.valid_receipt(receipt, identity)
                or receipt["version"] != "nico.ordinary-workflow-receipt.v1"
                or receipt["status"] != "verified" or receipt["inventory_complete"] is not True
                or identity["repository"] != "BoneManTGRM/NICO"
                or identity["commit_sha"] != _COMMIT or identity["tree_sha"] != _TREE
                or type(entries) is not list or not 0 < len(entries) <= workflows.MAX_WORKFLOW_FILES
                or len(entries) != receipt["eligible"] or type(raw) is not bytes or len(raw) != _SIZE):
            return None
        manifest = []
        seen = set()
        for row in entries:
            path, mode, oid, size = row["path"], row["mode"], row["sha"], row["size"]
            if (type(path) is not str or len(path) > 4096 or not workflows.workflow_path(path)
                    or path in seen or row["type"] != "blob" or mode not in ("100644", "100755")
                    or type(oid) is not str or not re.fullmatch("[0-9a-f]{40}", oid) or not oid.strip("0")
                    or type(size) is not int or not 0 <= size <= workflows.MAX_WORKFLOW_BYTES):
                return None
            seen.add(path)
            manifest.append((path, mode, oid, size))
        if ((_PATH, "100644", _BLOB, _SIZE) not in manifest
                or _digest(sorted(manifest)) != receipt["inventory_digest"]
                or hashlib.sha256(raw).hexdigest() != _SHA256):
            return None
        # The reviewed SHA-256 and Git blob are a pinned pair. No repeat YAML
        # parsing, repository reads, or execution in the collection path.
        fact = {
            "version": "nico.internal-ci-configured-shards.v1",
            "identity": dict(identity), "evidence_ledger_id": ledger_id,
            "receipt_sha256": receipt["digest"], "inventory_sha256": receipt["inventory_digest"],
            "workflow_git_oid": _BLOB, "workflow_sha256": _SHA256,
            "configured_shards": 12, "configured_fail_fast": False,
            "configured_aggregate_dependencies": ["qt_applicability", "quality", "test_shards"],
            "configured_aggregate_evaluation": "always",
            "scope": "Configuration only; no proof of execution, concurrency, or delivery speed.",
            "score_effect": "none",
        }
        return {**fact, "digest": _digest(fact)}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None
