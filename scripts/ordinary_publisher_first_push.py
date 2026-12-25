"""Choose owned Qt for the isolated first push, without hiding build evidence."""

import json
import os
from pathlib import Path
import subprocess

REPO = "BoneManTGRM/NICO"
BRANCH = "release/ordinary-publisher-1953-e9c35214"
REF = f"refs/heads/{BRANCH}"
REPO_ID = 1282576027
OWNER = "BoneManTGRM"
OWNER_ID = 235159333
COMMISSIONING_PARENT = "311bf87c61368ae86ecf621fa945861be55b9a71"

# Route CI only. The independent commissioning record must pin this
# selector's containing commit and tree outside the publisher checkout.
# Freeze the verifier (including the routing head, tree, payload and CI
# digest) and reader as reviewed Git blobs, without executing either.
COMMISSIONING_BLOBS = {
    ".github/workflows/nico-ci.yml": "71dd5727b13a0c2de098481a0c07a6d921be7ff7",
    ".github/workflows/ordinary-ci-publisher.yml": "7516afcb8a8ae8bb162cb622455a4038707360aa",
    ".github/workflows/ordinary-mirror-1948.yml": "08c39a49fdd0c3a180308d838c0c4e0db8a7a725",
    "tests/test_owned_ci_receipts.py": "715a66034ed3752484e7174db30c7c17c1182588",
    "scripts/ordinary_issue_1948.py": "39ac11eb7a1bc1165f5e95d98cf3c712c4db091a",
    "scripts/ordinary_receipt_1948.py": "f320ce6a5307f0d9f933508662ca8f465e39f49e",
    "vercel.json": "7b2a457f0fb191b63480306f0f8157e5dd3aa84b",
    "apps/web/vercel.json": "eab506681bbd4a606dd1b97a20461dcd249910de",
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
