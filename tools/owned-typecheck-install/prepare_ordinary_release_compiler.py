"""Run only the offline ordinary compiler-material preparation for its exact GitHub job."""
import argparse
import os
import subprocess
from pathlib import Path

from package_current_typecheck import prepare_from_archives, proof


stage = "github_scope"
SAFE_REASONS = frozenset({
    "typescript_lock_cache_not_restored", "typescript_archive_count",
    "typescript_cache_content_integrity", "typescript_locked_archive_missing",
    "typescript_locked_profile", "typescript_unreviewed_compiler",
    "typescript_generated_member_set", "typescript_target_profile_unsupported",
    "typescript_build_link", "typescript_installed_lock", "typescript_source_namespace",
    "typescript_private_material_changed",
})


def mark(phase):
    global stage
    stage = phase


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
                         root / "scripts/nico_ci_typescript_check.cjs", npm_cache=True, mark=mark)
    mark("compiler_commitment")
    digest = proof.producer_commitment(commit, tree, inputs, commit, tree, inventory)
    print(f"ordinary_compiler_preparation_only_sha256={digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    try:
        main(parser.parse_args().cache)
    except Exception as exc:
        # Publish only known stage and failure tokens, never subprocess output,
        # paths, environment, cache objects or unreviewed exception messages.
        if isinstance(exc, subprocess.TimeoutExpired):
            reason = "timeout"
        elif isinstance(exc, subprocess.CalledProcessError):
            reason = "subprocess_nonzero"
        elif isinstance(exc, FileNotFoundError):
            reason = "required_file_missing"
        elif type(exc) is ValueError and exc.args and exc.args[0] in SAFE_REASONS:
            reason = exc.args[0]
        elif isinstance(exc, ValueError):
            reason = "input_rejected"
        else:
            reason = "unexpected_failure"
        print(f"ordinary_compiler_preparation_failure stage={stage} reason={reason}", flush=True)
        raise SystemExit(1) from None
