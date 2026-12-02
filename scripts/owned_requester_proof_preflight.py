"""Fail closed before the separately commissioned ordinary requester CI proof."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
import re
import subprocess
from pathlib import Path

REPOSITORY = "BoneManTGRM/NICO"
REPOSITORY_ID = "1282576027"
REF = "refs/heads/fix/ordinary-direct-return-privacy"
SHA = re.compile(r"[0-9a-f]{40}")
# Fixed disposable runner-only endpoint shared with the existing PostgreSQL proof.
FIXTURE = "postgresql://nico:nico@127.0.0.1:5432/nico"


@dataclass(frozen=True)
class OrdinarySource:
    repository: str
    repository_id: str
    commit: str
    tree: str


def commissioned_source() -> OrdinarySource:
    # Assess an actual historical revision of NICO before the first archived
    # C++ sample. The workflow still runs its exact, independently pinned
    # release candidate. Dispatch cannot redirect either source to another repo.
    return OrdinarySource(
        REPOSITORY,
        REPOSITORY_ID,
        "faaa10b037eb58e4175561b96dadf0d929764df4",
        "2b34a0dcd034e872c21142b4c742b63e80c08714",
    )


def verify(worktree: Path, expected_checkout: str, expected_tree: str) -> None:
    if not SHA.fullmatch(expected_checkout) or not SHA.fullmatch(expected_tree):
        raise ValueError("invalid_exact_source_pin")
    required = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": REPOSITORY,
        "GITHUB_REPOSITORY_ID": REPOSITORY_ID,
        "GITHUB_REF": REF,
        "GITHUB_SHA": expected_checkout,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "NICO_TEST_DATABASE_URL": FIXTURE,
    }
    if any(os.environ.get(key) != value for key, value in required.items()):
        raise ValueError("uncommissioned_requester_proof_context")
    if os.environ.get("DATABASE_URL") != FIXTURE:
        raise ValueError("requester_proof_database_is_not_disposable")
    checkout = worktree.resolve(strict=True)
    workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
    if checkout != workspace:
        raise ValueError("unexpected_requester_proof_checkout")
    observed = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD", "HEAD^{tree}"],
        text=True, stderr=subprocess.DEVNULL,
    ).splitlines()
    if observed != [expected_checkout, expected_tree]:
        raise ValueError("requester_proof_checkout_pin_mismatch")
    dirty = subprocess.check_output(
        ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=no"],
        stderr=subprocess.DEVNULL,
    )
    if dirty:
        raise ValueError("requester_proof_checkout_dirty")
    source = commissioned_source()
    if (source.repository != REPOSITORY or source.repository_id != REPOSITORY_ID
            or not SHA.fullmatch(source.commit) or not SHA.fullmatch(source.tree)
            or (source.commit, source.tree) == (expected_checkout, expected_tree)):
        raise ValueError("unverified_nico_only_ordinary_source")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tree", required=True)
    args = parser.parse_args()
    try:
        verify(args.checkout, args.sha, args.tree)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError):
        # Never emit environment values, URLs or git subprocess output.
        raise SystemExit("Owned requester proof preflight refused") from None
    print("Owned requester proof preflight passed")


if __name__ == "__main__":
    main()
