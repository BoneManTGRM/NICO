"""Replay one exact NICO CI capacity configuration fact, without executing it."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

_COMMIT = "3651e708d577bd935381ecfa955af41b23ce75df"
_TREE = "3c05b2192f3594970237e0ecf2adaf5cbf226ac0"
_PATH = ".github/workflows/nico-ci.yml"
_BLOB = "84ebf237add5880227c403dc921ea1ba20486bcc"
_SHA256 = "f78ebeff836033d681ded4cf62066f78a9ac5711c80789b669d3035ea2f47b09"
_NEEDS = ["qt_applicability", "quality", "test_shards"]


def _git(*args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "--no-lazy-fetch", *args],
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
    )


def replay():
    import yaml

    if (_git("rev-parse", "--verify", _COMMIT + "^{tree}") != (_TREE + "\n").encode()
            or _git("ls-tree", "--full-tree", _TREE, "--", _PATH)
            != f"100644 blob {_BLOB}\t{_PATH}\n".encode()):
        raise ValueError("workflow Git identity unverified")
    raw = _git("cat-file", "blob", _BLOB)
    if hashlib.sha256(raw).hexdigest() != _SHA256:
        raise ValueError("workflow bytes unverified")
    try:
        jobs = yaml.load(raw, Loader=yaml.BaseLoader)["jobs"]
    except yaml.YAMLError as err:
        raise ValueError("workflow structure unavailable") from err
    strategy = jobs["test_shards"]["strategy"]
    aggregate = jobs["test"]
    shard_indices = [str(i) for i in range(12)]
    if (strategy != {"fail-fast": "false", "matrix": {"shard": shard_indices}}
            or aggregate["needs"] != _NEEDS or aggregate["if"] != "${{ always() }}"):
        raise ValueError("expected capacity declaration not reproduced")
    return {"version": "nico.source-ci-capacity-configuration.v1", "status": "source_match",
            "repository": "BoneManTGRM/NICO", "revision": _COMMIT, "tree": _TREE,
            "workflow": {"path": _PATH, "git_oid": _BLOB, "sha256": _SHA256},
            "configured_shards": len(shard_indices), "configured_fail_fast": False,
            "configured_aggregate_dependencies": _NEEDS, "configured_aggregate_evaluation": "always",
            "scope": "One exact workflow's configured matrix and aggregate; no execution or delivery speed.",
            "score_effect": "none"}


if __name__ == "__main__":
    try:
        print(json.dumps(replay(), indent=2, sort_keys=True))
    except (ImportError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        print(json.dumps({"status": "unknown", "score_effect": "none"}))
        sys.exit(2)
