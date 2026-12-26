"""Choose owned Qt for the isolated first push, without hiding build evidence."""

import json
import os
from pathlib import Path
import subprocess

REPO = "BoneManTGRM/NICO"
BRANCH = "release/ordinary-publisher-1953-e9c35214-v2"
REF = f"refs/heads/{BRANCH}"
REPO_ID = 1282576027
OWNER = "BoneManTGRM"
OWNER_ID = 235159333
COMMISSIONING_PARENT = "54b52c457ae8ef00d69655d8da9bb86b31c5792f"

# Route CI only. The independent commissioning record must pin this
# selector's containing commit and tree outside the publisher checkout.
# Freeze the verifier (including the routing head, tree, payload and CI
# digest) and reader as reviewed Git blobs, without executing either.
COMMISSIONING_BLOBS = {
    ".github/workflows/nico-ci.yml": "054fbf01f9658e3d0fd845957ca81e80f5c43f34",
    ".github/workflows/ordinary-ci-publisher.yml": "a2c3bd9efdf1ab542e0fce4cf5d3394bbbf740b6",
    ".github/workflows/ordinary-mirror-1948.yml": "49e9c0fe4dfa8bd145876c88208d4bc14df4a2d2",
    "tests/test_owned_ci_receipts.py": "09c426d51e8ef820197cd6b15a5450a9e560a691",
    "scripts/ordinary_issue_1948.py": "7c6379ae3ad686c7e515a9018cd8cb01c8cea6ea",
    "scripts/ordinary_receipt_1948.py": "01c786f48e350aabb569b178d22e73d388885f90",
    "vercel.json": "fa71c93e991ca4ab7776f7da5312207c0a8aeb14",
    "apps/web/vercel.json": "5da76a915577c093d0456ed16e024154d6023443",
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
