"""Choose owned Qt for the isolated first push, without hiding build evidence."""

import json
import os
from pathlib import Path
import subprocess

REPO = "BoneManTGRM/NICO"
BRANCH = "release/ordinary-ci-publisher"
REF = f"refs/heads/{BRANCH}"
REPO_ID = 1282576027
OWNER = "BoneManTGRM"
OWNER_ID = 235159333
COMMISSIONING_PARENT = "30de43d2cd0399688b264b720ce5f7c2c29727b9"

# Route CI only. The independent commissioning record must pin this
# selector's containing commit and tree outside the publisher checkout.
# Freeze the verifier (including the routing head, tree, payload and CI
# digest) and reader as reviewed Git blobs, without executing either.
COMMISSIONING_BLOBS = {
    "scripts/ordinary_receipt_1948.py": "c6a7f7b96a7125489960e609e7ca468b6eb2377f",
    ".github/workflows/ordinary-ci-publisher.yml": "46acf72e6b6f97d8522f7b7464891bcf698df510",
    ".github/workflows/ordinary-mirror-1948.yml": "40873c1bb6b82ebf66ca786ef7821f8b66951abb",
    "scripts/ordinary_issue_1948.py": "c03cfca19a49092a52897a7f56014192490fc294",
    "scripts/ordinary_merge_verdict.py": "437ee8e041a9e57035e9a07518f18ac1a5a139ce",
    "scripts/ordinary_github_evidence_reader.py": "7590544c43bc057f9f4350152a14e276a4a707e2",
    "tests/test_owned_ci_receipts.py": "291956a538a7d0438a37b002408e181bd2d0c056",
}
CHANGED = set(COMMISSIONING_BLOBS) - {
    "scripts/ordinary_issue_1948.py", "scripts/ordinary_merge_verdict.py",
    "scripts/ordinary_github_evidence_reader.py",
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
        or event.get("forced") is not False or event.get("created") is not False
        or event.get("before") != COMMISSIONING_PARENT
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
