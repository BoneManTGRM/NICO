"""Small public receipts for verified CI evidence. Raw inputs stay inside the job."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

RECEIPT = "ci-audit-receipt.json"
PROFILES = {
    "audit-evidence": {"pip-audit", "npm-audit"},
    "security-audit": {"pip-audit", "npm-audit", "osv-scanner", "bandit", "semgrep",
                       "gitleaks", "trufflehog", "credential-scan", "eslint", "typescript"},
}
COMPLETED = {"completed", "completed_clean", "completed_with_findings"}


def sha(value, length):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def workflow_identity(expected_commit, *, repo=None):
    commit, tree = subprocess.check_output(
        ["git", "show", "-s", "--format=%H %T", "HEAD"], text=True,
        cwd=repo, stderr=subprocess.PIPE if repo is not None else None,
    ).split()
    repository = os.environ["GITHUB_REPOSITORY"]
    run_id = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    if (repository != "BoneManTGRM/NICO" or commit != expected_commit or not sha(commit, 40)
            or not sha(tree, 40) or not all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (run_id, attempt))):
        raise ValueError("invalid CI proof identity")
    return {"repository": repository, "commit": commit, "tree": tree, "run_id": run_id, "attempt": attempt}


def component(path, *, allow_empty=False):
    if path.is_symlink() or not path.is_file():
        raise ValueError("proof component missing or not a regular file")
    raw = path.read_bytes()
    if not raw and not allow_empty:
        raise ValueError("empty proof component")
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def validate(receipt, profile, identity):
    if (not isinstance(receipt, dict) or set(receipt) != {"schema", "profile", "identity", "tools"}
            or receipt["schema"] != "nico.ci_audit_receipt.v1" or receipt["profile"] != profile
            or receipt["identity"] != identity or not sha(identity.get("commit"), 40)
            or not sha(identity.get("tree"), 40)):
        raise ValueError("CI receipt identity mismatch")
    tools = receipt["tools"]
    if not isinstance(tools, dict) or set(tools) != PROFILES[profile]:
        raise ValueError("CI receipt tool inventory mismatch")
    for record in tools.values():
        if (not isinstance(record, dict)
                or set(record) != {"status", "finding_count", "artifact_hash", "capture_complete"}
                or record["status"] not in COMPLETED | {"unavailable"}
                or type(record["finding_count"]) is not int or not 0 <= record["finding_count"] <= 10_000_000
                or type(record["capture_complete"]) is not bool
                or not sha(record["artifact_hash"], 64)):
            raise ValueError("invalid bounded audit observation")
    return tools


def build(profile, root, identity):
    if profile == "audit-evidence":
        raw = {}
        for tool in sorted(PROFILES[profile]):
            path = root / (tool + "-results.json")
            data = json.loads(path.read_bytes())
            if tool == "pip-audit":
                deps = data["dependencies"]
                if not isinstance(deps, list) or not all(isinstance(dep.get("vulns"), list) for dep in deps):
                    raise ValueError("pip-audit emitted invalid dependencies")
                count = sum(len(dep["vulns"]) for dep in deps)
            else:
                count = data["metadata"]["vulnerabilities"]["total"]
            raw[tool] = {"status": "completed", "finding_count": count, "artifact": path.name,
                         "artifact_hash": component(path)["sha256"]}
    else:
        manifest = json.loads((root / "scanner-worker-artifact.json").read_bytes())
        if (manifest["security_gate"]["status"] != "passed" or manifest["worker_execution_state"] != "completed"
                or manifest["repository"] != identity["repository"] or manifest["run_id"] != identity["run_id"]
                or manifest["trufflehog_capture_contract"] != "sanitized_v1"):
            raise ValueError("security gate is not complete for this run")
        raw = manifest["tools"]

    tools = {}
    for name in sorted(PROFILES[profile]):
        record = raw[name]
        # The enforced sanitized TruffleHog contract emits empty JSONL for zero observations.
        allow_empty = name == "trufflehog" and record["status"] == "completed" and record["finding_count"] == 0
        digest = component(root / record["artifact"], allow_empty=allow_empty)["sha256"]
        if digest != record["artifact_hash"]:
            raise ValueError("scanner evidence bytes changed")
        tools[name] = {"status": record["status"] if record["status"] in COMPLETED else "unavailable",
                       "finding_count": record["finding_count"], "artifact_hash": digest,
                       "capture_complete": record.get("capture_complete", True)}
    receipt = {"schema": "nico.ci_audit_receipt.v1", "profile": profile, "identity": identity, "tools": tools}
    validate(receipt, profile, identity)
    return receipt


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    identity = workflow_identity(os.environ["GITHUB_SHA"])
    Path(RECEIPT).write_text(json.dumps(build(args.profile, args.root, identity), sort_keys=True) + "\n")
