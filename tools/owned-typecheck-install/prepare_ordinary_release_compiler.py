"""Run only the offline ordinary compiler-material preparation for its exact GitHub job."""
import argparse
import os
from pathlib import Path

from package_current_typecheck import prepare_from_archives, proof


def main(cache):
    root = Path(__file__).resolve().parents[2]
    env = os.environ
    value = {"GITHUB_REPOSITORY":"BoneManTGRM/NICO", "GITHUB_REPOSITORY_ID":"1282576027",
             "GITHUB_EVENT_NAME":"workflow_dispatch", "GITHUB_REF":"refs/heads/release/ordinary-self-serve",
             "GITHUB_RUN_ATTEMPT":"1"}
    proof.require(all(env.get(k) == v for k, v in value.items()), "typescript_prep_workflow_scope")
    commit = proof.git(root, "rev-parse", "HEAD").decode().strip()
    tree = proof.git(root, "rev-parse", "HEAD^{tree}").decode().strip()
    proof.require(commit == env.get("GITHUB_SHA"), "typescript_prep_workflow_commit")
    inputs, inventory = prepare_from_archives(root, commit, tree, cache, None,
                         root / "scripts/nico_ci_typescript_check.cjs", npm_cache=True)
    digest = proof.producer_commitment(commit, tree, inputs, commit, tree, inventory)
    print(f"ordinary_compiler_preparation_only_sha256={digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    try:
        main(parser.parse_args().cache)
    except Exception:
        raise SystemExit("Ordinary compiler preparation did not complete.") from None
