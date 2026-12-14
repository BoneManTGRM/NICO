"""Use the existing exact GitHub proof for an owner-commissioned release check."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


REPO = "BoneManTGRM/NICO"
REPO_ID = "1282576027"
SOURCE_COMMIT = "cb9cdbdcce1e038878d1a3ea01ac5ab884f9ac59"
SOURCE_TREE = "207bdc72dd4d5e30a472ee0a938826294440f613"
REVIEW_BRANCH = "qualification/owned-requester-evidence"
SHA = re.compile(r"[0-9a-f]{40}")
NUMBER = re.compile(r"[1-9][0-9]{0,19}")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate configuration")
    return result


def _checkout_commission(env):
    event_name = env["GITHUB_EVENT_NAME"]
    run_id = env["GITHUB_RUN_ID"]
    if (env["GITHUB_REPOSITORY"] != REPO or env["GITHUB_REPOSITORY_ID"] != REPO_ID
            or env["GITHUB_RUN_ATTEMPT"] != "1" or not NUMBER.fullmatch(run_id)
            or env.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or env.get("GITHUB_JOB") != "anonymous-public-release"
            or not env.get("GITHUB_WORKFLOW_REF", "").startswith(
                REPO + "/.github/workflows/provider-live-acceptance.yml@refs/")):
        raise ValueError("incorrect workflow context")
    with Path(env["GITHUB_EVENT_PATH"]).open("rb") as stream:
        raw_event = stream.read(2 * 1024 * 1024 + 1)
    if len(raw_event) > 2 * 1024 * 1024:
        raise ValueError("event too large")
    event = json.loads(raw_event, object_pairs_hook=_unique)
    if str(event["repository"]["id"]) != REPO_ID:
        raise ValueError("incorrect event repository")
    if event_name == "pull_request":
        pr = event["pull_request"]
        if (event["action"] not in {"opened", "synchronize", "reopened"}
                or pr["head"]["ref"] != REVIEW_BRANCH or pr["base"]["ref"] != "main"
                or any(str(pr[side]["repo"]["id"]) != REPO_ID for side in ("head", "base"))):
            raise ValueError("incorrect review scope")
        number = event["number"]
        if type(number) is not int or number < 1 or env["GITHUB_REF"] != f"refs/pull/{number}/merge":
            raise ValueError("incorrect review ref")
        event_sha = pr["head"]["sha"]
    elif event_name == "push" and event["ref"] == env["GITHUB_REF"] == "refs/heads/main":
        event_sha = event["after"]
    else:
        raise ValueError("incorrect event")
    commit, tree = subprocess.check_output(
        ["git", "show", "-s", "--format=%H %T", "HEAD"], text=True, timeout=10,
    ).split()
    if commit != event_sha or not SHA.fullmatch(commit) or not SHA.fullmatch(tree):
        raise ValueError("incorrect checkout")
    raw = env.get("NICO_CI_GITHUB_RELEASE_COMMISSION", "")
    if not raw or len(raw) > 1024:
        raise ValueError("missing release commission")
    pin = json.loads(raw, object_pairs_hook=_unique)
    now = int(time.time())
    scope = {
        "schema": "nico.github-provider-release-commission.v1", "event": event_name,
        "workflow_sha": commit, "workflow_tree": tree, "repository": REPO,
        "repository_id": REPO_ID, "source_commit": SOURCE_COMMIT, "source_tree": SOURCE_TREE,
    }
    if (not isinstance(pin, dict) or type(pin.get("expires_at")) is not int
            or not now < pin["expires_at"] <= now + 24 * 60 * 60
            or {k: v for k, v in pin.items() if k != "expires_at"} != scope):
        raise ValueError("commission scope mismatch")
    return commit, tree, run_id


def main(mode):
    if mode not in ("collect", "verify"):
        raise ValueError("incorrect invocation")
    commit, tree, run_id = _checkout_commission(os.environ)
    evidence = "audit-results/provider-live-acceptance.json"
    args = [
        sys.executable, "scripts/provider_live_acceptance.py",
        "--provider", "github", "--repository", REPO,
        "--revision", SOURCE_COMMIT, "--expected-repository-id", REPO_ID,
        "--expected-source-tree", SOURCE_TREE,
        "--workflow-sha", commit, "--workflow-tree", tree,
        "--expected-workflow-sha", commit, "--expected-workflow-tree", tree,
        "--workflow-run-id", run_id, "--workflow-run-attempt", "1", "--passes", "2",
        "--access-mode", "anonymous_public", "--expected-outcome", "success",
    ]
    if mode == "collect":
        args.extend(("--output", evidence))
    else:
        args.extend(("--verify-artifact", evidence, "--receipt", "audit-results/provider-receipt.json"))
    return subprocess.run(args, check=False).returncode


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("incorrect invocation")
        code = main(sys.argv[1])
    except (KeyError, TypeError, AttributeError, ValueError, OSError, subprocess.SubprocessError):
        print("NICO GitHub provider check has no valid exact-release commission", file=sys.stderr)
        code = 1
    raise SystemExit(code)
