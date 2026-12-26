"""Choose owned Qt for the isolated first push, without hiding build evidence."""

import json
import os
from pathlib import Path
import subprocess

REPO = "BoneManTGRM/NICO"
BRANCH = "release/ordinary-landed-1953-be72c77a"
REF = f"refs/heads/{BRANCH}"
REPO_ID = 1282576027
OWNER = "BoneManTGRM"
OWNER_ID = 235159333
COMMISSIONING_PARENT = "3ca766426534849619497bfd1507b32c71744233"

# Route CI only. The independent commissioning record must pin this
# selector's containing commit and tree outside the publisher checkout.
# Freeze the verifier (including the routing head, tree, payload and CI
# digest) and reader as reviewed Git blobs, without executing either.
COMMISSIONING_BLOBS = {
    ".github/workflows/nico-ci.yml": "08c56e492f129c2968e82195dc0bca17eb25dd2f",
    ".github/workflows/ordinary-ci-publisher.yml": "7b17c42120c9c5624947a58b83ce54f94e9d3325",
    ".github/workflows/ordinary-mirror-1948.yml": "258ff96e3746dc4b4e2d851c6f9375cc108670e7",
    "tests/test_owned_ci_receipts.py": "d6d71c9e984bae67e8871b57d4a1e8df22a56622",
    "scripts/ordinary_issue_1948.py": "25d62f3cddd18106e613471e0f615665ee538bb7",
    "scripts/ordinary_receipt_1948.py": "681a15da5b054819573edbeacb9b7615db71ee9d",
    "vercel.json": "bdc078c4a9e8ed9e70aee4f2e6fb294ac15d3635",
    "apps/web/vercel.json": "f2f8a8c41b8ebe5479ce136cb5b72339f18916b9",
    "scripts/ordinary_merge_verdict.py": "a32f01f1006d521576b285bce2639cb5763ae9f2",
    "scripts/ordinary_github_evidence_reader.py": "5cdeb8ad487156086a07c518a59e0711cc11b1b2",
}
CHANGED = set(COMMISSIONING_BLOBS) - {
    "scripts/ordinary_merge_verdict.py", "scripts/ordinary_github_evidence_reader.py",
}
COMMISSIONING_PATHS = CHANGED | {"scripts/ordinary_publisher_first_push.py"}


def git(*args: str) -> str:
    return subprocess.check_output(
        ("git", *args), text=True, timeout=20,
        env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"},
    ).rstrip("\n")


def main() -> bool:
    ref = os.environ.get("GITHUB_REF")
    head_ref = os.environ.get("GITHUB_HEAD_REF")
    if ref != REF and head_ref != BRANCH:
        return False
    if (
        ref != REF or head_ref
        or os.environ.get("GITHUB_REPOSITORY") != REPO
        or os.environ.get("GITHUB_REPOSITORY_ID") != str(REPO_ID)
        or os.environ.get("GITHUB_ACTOR") != OWNER
        or os.environ.get("GITHUB_ACTOR_ID") != str(OWNER_ID)
        or os.environ.get("GITHUB_TRIGGERING_ACTOR") != OWNER
        or os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
    ):
        raise SystemExit("Ordinary publisher requires an approved first-attempt push")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    head = git("rev-parse", "HEAD")
    if (
        head != os.environ.get("GITHUB_SHA") or event.get("after") != head
        or event.get("ref") != REF or event.get("deleted") is not False
        or event.get("forced") is not False or event.get("created") is not True
        or event.get("before") != "0" * 40
        or event["repository"]["full_name"] != REPO or event["repository"]["id"] != REPO_ID
        or event["sender"]["login"] != OWNER or event["sender"]["id"] != OWNER_ID
        or os.environ.get("GITHUB_WORKFLOW_SHA") != head
        or os.environ.get("GITHUB_WORKFLOW_REF") not in {
            f"{REPO}/.github/workflows/{name}.yml@{REF}"
            for name in ("ordinary-ci-publisher", "nico-ci", "ordinary-mirror-1948")
        }
    ):
        raise SystemExit("Ordinary publisher event or production parent mismatch")
    parent = COMMISSIONING_PARENT
    if git("show", "-s", "--format=%P", head) != parent:
        raise SystemExit("Ordinary publisher commit does not have the sole pinned parent")
    changed = git("diff-tree", "-r", "--no-renames", "--name-only", "-z", parent, head)
    paths = changed.split("\0")
    if paths[-1:] != [""] or frozenset(paths[:-1]) != COMMISSIONING_PATHS:
        raise SystemExit("Ordinary publisher changed-path inventory mismatch")
    for path, blob in COMMISSIONING_BLOBS.items():
        if git("ls-tree", head, "--", path) != f"100644 blob {blob}\t{path}":
            raise SystemExit("Ordinary publisher commissioning blob mismatch")
    return True


if __name__ == "__main__":
    print("true" if main() else "false")
