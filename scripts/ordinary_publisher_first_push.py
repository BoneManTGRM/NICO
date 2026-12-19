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
        raise SystemExit("Ordinary publisher requires the first approved creation push")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    head = git("rev-parse", "HEAD")
    if (
        head != os.environ.get("GITHUB_SHA") or event.get("after") != head
        or event.get("ref") != REF or event.get("before") != "0" * 40
        or event.get("created") is not True or event.get("deleted") is not False
        or event.get("forced") is not False or git("show", "-s", "--format=%P", head) != BASE
    ):
        raise SystemExit("Ordinary publisher event or production parent mismatch")
    changed = git("diff-tree", "-r", "--no-renames", "--name-only", "-z", BASE, head)
    paths = changed.split("\0")
    if paths[-1:] != [""] or frozenset(paths[:-1]) != EXPECTED_PATHS:
        raise SystemExit("Ordinary publisher changed-path inventory mismatch")
    return True


if __name__ == "__main__":
    print("true" if main() else "false")
