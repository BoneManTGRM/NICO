"""Fail closed before the separately commissioned ordinary requester CI proof."""
from __future__ import annotations

import argparse
import json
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
    verified_source = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "--verify", f"{source.commit}^{{commit}}"],
        text=True, stderr=subprocess.DEVNULL,
    ).strip()
    verified_tree = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "--verify", f"{source.commit}^{{tree}}"],
        text=True, stderr=subprocess.DEVNULL,
    ).strip()
    if (verified_source, verified_tree) != (source.commit, source.tree):
        raise ValueError("commissioned_typescript_source_mismatch")
    if (source.commit, source.tree) != (
        "faaa10b037eb58e4175561b96dadf0d929764df4",
        "2b34a0dcd034e872c21142b4c742b63e80c08714",
    ):
        raise ValueError("commissioned_typescript_source_not_approved")
    inputs = {
        "apps/web/next.config.js": "41f4e09e497457f5beb821c5600928da76c14d12",
        "apps/web/package.json": "8768a9cbd64b2a1c854413f4dc2376020958a2cd",
        "apps/web/package-lock.json": "7a4616bbd023f531925ec77f63614c80dc7e94c3",
        "apps/web/tsconfig.json": "933f02a9990bc4710b86507da9eb3bf8b283ff22",
        "apps/web/next-env.d.ts": "ce4e94a6b10f160ee021fe18939af160d2927dcf",
    }
    rows = subprocess.check_output(
        ["git", "-C", str(checkout), "ls-tree", "--full-tree", "-z", source.tree, "--", *inputs],
        stderr=subprocess.DEVNULL,
    )
    expected = {path.encode("ascii"): b"100644 blob " + oid.encode("ascii") for path, oid in inputs.items()}
    observed = {}
    for row in rows.split(b"\0"):
        if not row:
            continue
        metadata, separator, path = row.partition(b"\t")
        if not separator or path in observed or expected.get(path) != metadata:
            raise ValueError("commissioned_typescript_input_mismatch")
        observed[path] = metadata
    if observed != expected:
        raise ValueError("commissioned_typescript_input_missing")

    # The protected producer must use only the exact NICO lock and the reviewed
    # Next config. This preflight never installs, generates or executes inputs.
    def read_manifest(path):
        raw = subprocess.check_output(
            ["git", "-C", str(checkout), "cat-file", "blob", inputs[path]],
            stderr=subprocess.DEVNULL,
        )
        if not raw or len(raw) > 64 * 1024:
            raise ValueError("commissioned_typescript_manifest_size")
        return json.loads(raw)

    package = read_manifest("apps/web/package.json")
    lock = read_manifest("apps/web/package-lock.json")
    if (package.get("packageManager") != "npm@10.8.2"
            or package.get("engines", {}).get("node") != "24.x"
            or lock.get("lockfileVersion") != 3):
        raise ValueError("commissioned_typescript_toolchain_mismatch")
    packages = lock.get("packages")
    if (not isinstance(packages, dict) or len(packages) != 64
            or packages.get("", {}).get("dependencies") != package.get("dependencies")
            or packages.get("node_modules/next", {}).get("version") != "16.3.5"
            or packages.get("node_modules/typescript", {}).get("version") != "6.0.3"):
        raise ValueError("commissioned_typescript_dependency_inventory")
    for path, entry in packages.items():
        if not path:
            continue
        if (not path.startswith("node_modules/") or not isinstance(entry, dict)
                or entry.get("link") or not isinstance(entry.get("resolved"), str)
                or not re.fullmatch(
                    r"https://registry\.npmjs\.org/[A-Za-z0-9@._+%/-]+\.tgz",
                    entry["resolved"],
                )
                or not isinstance(entry.get("integrity"), str)
                or not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", entry["integrity"])):
            raise ValueError("commissioned_typescript_dependency_unpinned")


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
