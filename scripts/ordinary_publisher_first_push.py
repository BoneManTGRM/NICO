"""Choose owned Qt for the isolated first push, without hiding build evidence."""

import json
import os
from pathlib import Path
import subprocess

REPO = "BoneManTGRM/NICO"
BRANCH = "release/ordinary-landed-1956-8200f352"
REF = f"refs/heads/{BRANCH}"
REPO_ID = 1282576027
OWNER = "BoneManTGRM"
OWNER_ID = 235159333
COMMISSIONING_PARENT = "06ebc81132a126708bf66abe928237205665206b"

# Route CI only. The independent commissioning record must pin this
# selector's containing commit and tree outside the publisher checkout.
# Freeze the verifier (including the routing head, tree, payload and CI
# digest) and reader as reviewed Git blobs, without executing either.
COMMISSIONING_BLOBS = {
    ".github/workflows/nico-ci.yml": "6f2b02e3af150fb72025707e63ef1946a4dd6c9a",
    ".github/workflows/ordinary-ci-publisher.yml": "002d753b1cec1d298d40c94b9a00310a1779ff8e",
    ".github/workflows/ordinary-mirror-1948.yml": "43b54e8bfa280702a3310e9125ef3ece063f20f3",
    "apps/web/vercel.json": "07cde05c7c1702919ac7bf92f3c9cbb6a5114e22",
    "scripts/ordinary_github_evidence_reader.py": "1093b1b10c0877ff5405662de4173f4c69e1eda2",
    "scripts/ordinary_issue_1948.py": "05436154a1fe7e892308134fdd2f5d03f52ea35e",
    "scripts/ordinary_merge_verdict.py": "402a466b2928754012a7c43116fa133e71c4458f",
    "scripts/ordinary_receipt_1948.py": "88fbb4218e38851e0b396032270fc21baedc3119",
    "tests/test_owned_ci_receipts.py": "94b8cf90997b21455b4f02ffbea349b973df3b83",
    "vercel.json": "15590feeca6fa3b1a46f508eb03524632c724096"
}
CHANGED = set(COMMISSIONING_BLOBS) - {'scripts/ordinary_merge_verdict.py': None, 'scripts/ordinary_github_evidence_reader.py': None}.keys()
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
