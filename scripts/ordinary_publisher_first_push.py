"""Choose owned Qt for the isolated first push, without hiding build evidence."""

import json
import os
from pathlib import Path
import subprocess

REPO = "BoneManTGRM/NICO"
BRANCH = "release/ordinary-ci-publisher"
REF = f"refs/heads/{BRANCH}"
BASE = "bb832500af802c18477fbc24eb6577930008a257"
EXPECTED_PATHS = frozenset({
    ".github/workflows/nico-ci.yml",
    "apps/web/vercel.json",
    "scripts/ordinary_publisher_first_push.py",
    "tests/test_owned_ci_receipts.py",
    "vercel.json",
})


# One credential-free publisher source update, directly following the
# verified first creation. This selector does not authorize a remote write.
PUBLISHER_BOOTSTRAP = "61cd15e1addbed4adac95e4c10d661e4036e4b32"
COMMISSIONING_PATHS = frozenset({
    ".github/workflows/ordinary-ci-publisher.yml",
    "scripts/ordinary_merge_verdict.py",
    "scripts/ordinary_github_evidence_reader.py",
    "scripts/ordinary_publisher_first_push.py",
    "tests/test_owned_ci_receipts.py",
})

# Separate source-only commissioning successor. This admits no credentials,
# publication, deployment, PR, dispatch, rerun, or later branch update.
COMMISSIONING_PARENT = "a68bbb0b50d40ba19d0d7b0d3caa68f58bb5d0a2"
COMMISSIONING_SUCCESSOR_PATHS = COMMISSIONING_PATHS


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
        or os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
    ):
        raise SystemExit("Ordinary publisher requires an approved first-attempt push")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    head = git("rev-parse", "HEAD")
    if (
        head != os.environ.get("GITHUB_SHA") or event.get("after") != head
        or event.get("ref") != REF or event.get("deleted") is not False
        or event.get("forced") is not False
    ):
        raise SystemExit("Ordinary publisher event or production parent mismatch")
    before = event.get("before")
    if before == "0" * 40 and event.get("created") is True:
        parent, expected_paths = BASE, EXPECTED_PATHS
    elif before == PUBLISHER_BOOTSTRAP and event.get("created") is False:
        parent, expected_paths = PUBLISHER_BOOTSTRAP, COMMISSIONING_PATHS
    elif before == COMMISSIONING_PARENT and event.get("created") is False:
        parent, expected_paths = COMMISSIONING_PARENT, COMMISSIONING_SUCCESSOR_PATHS
    else:
        raise SystemExit("Ordinary publisher push is outside the pinned transition")
    if git("show", "-s", "--format=%P", head) != parent:
        raise SystemExit("Ordinary publisher commit does not have the sole pinned parent")
    changed = git("diff-tree", "-r", "--no-renames", "--name-only", "-z", parent, head)
    paths = changed.split("\0")
    if paths[-1:] != [""] or frozenset(paths[:-1]) != expected_paths:
        raise SystemExit("Ordinary publisher changed-path inventory mismatch")
    return True


if __name__ == "__main__":
    print("true" if main() else "false")
