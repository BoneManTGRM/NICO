"""Select the owned requester CI route from Actions metadata and the checked-out Git range."""
from __future__ import annotations

import json
import os
import re
import subprocess
from tempfile import TemporaryDirectory
from fnmatch import fnmatchcase
from pathlib import Path

REPOSITORY = "BoneManTGRM/NICO"
MAIN_REF = "refs/heads/main"
NATIVE_REPORT_BRANCH = "refs/heads/release/native-report-seals"
_NATIVE_PARENT = "d0a27829e2bb805d9f8d8a68bfe99d16ba7ca84d"
_NATIVE_PAYLOAD_TREE = "6728040e02e374f55a978ea984fa1ecd1039c1f5"
_NATIVE_PREVIOUS_GATE = "0b44b3a34b31e522eaa0179778e676bc46f1435d"
OWNED_BRANCHES = {
    "release/ordinary-self-serve", "qualification/owned-requester-evidence",
    "release/ordinary-requester-pdf-status",
    "release/ordinary-coverage-reasons",
}
REQUESTER_PATHS = (
    "apps/web/app/requester/*", "apps/web/app/es/requester/*", "apps/web/app/assessment/*",
    "apps/web/app/es/assessment/*", "nico/self_serve_candidate/*", "nico/assessment_cpp_*",
    "nico/assessment_worker_*", "nico/native_automated_issuance.py", "nico/native_build_report_status.py",
    "nico/comprehensive_automated_delivery_v1.py", "nico/comprehensive_api_routes.py",
    "nico/api/specialist_ship_ready_bootstrap.py", "nico/comprehensive_native_providers*.py",
    "scripts/*requester*.py", "scripts/*self_serve*.py", "scripts/verify_owned_native_contracts.py",
    ".github/workflows/cpp-*.yml", "docker/assessment-cpp*.Dockerfile",
    "scripts/nico_production_ci_fixture.py", ".github/workflows/spanish-comprehensive-production-proof.yml",
)


def touches_requester_release(event: dict, revision: str, repository: str, ref: str) -> bool:
    before = event.get("before")
    if (repository != REPOSITORY or ref != MAIN_REF or event.get("ref") != MAIN_REF
            or not isinstance(before, str) or not re.fullmatch(r"[0-9a-f]{40}", before)
            or not re.fullmatch(r"[0-9a-f]{40}", revision) or before in ("0" * 40, revision)
            or event.get("after") != revision or event.get("forced") is not False):
        raise ValueError("Unverified protected main push range")
    subprocess.run(["git", "merge-base", "--is-ancestor", before, revision], check=True)
    paths = subprocess.check_output([
        "git", "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", before, revision,
    ]).split(b"\0")
    return any(fnmatchcase(os.fsdecode(path), pattern) for path in paths for pattern in REQUESTER_PATHS)


def _native_reviewed_transition(head: str) -> bool:
    """Match the exact reviewed payload without embedding this file's hash in itself."""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return False
    raw = subprocess.check_output(["git", "--no-replace-objects", "cat-file", "commit", head])
    parents = [line for line in raw.split(b"\n\n", 1)[0].splitlines() if line.startswith(b"parent ")]
    if parents != [f"parent {_NATIVE_PARENT}".encode("ascii")]:
        return False
    with TemporaryDirectory(prefix="nico-native-scope-") as directory:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(directory) / "index")}
        subprocess.run(["git", "--no-replace-objects", "read-tree", head], env=env, check=True)
        subprocess.run(["git", "update-index", "--info-only", "--cacheinfo", "100644",
                        _NATIVE_PREVIOUS_GATE, "scripts/requester_ci_scope.py"], env=env, check=True)
        approval_tree = subprocess.check_output(["git", "write-tree", "--missing-ok"], env=env).decode().strip()
    return approval_tree == _NATIVE_PAYLOAD_TREE


def owned_ci_route(event_type: str, event: dict, repository: str, ref: str, head: str) -> bool:
    if repository != REPOSITORY:
        return False
    if event_type == "pull_request":
        pr = event["pull_request"]
        if not head or pr["head"]["sha"] != head:
            raise ValueError("Unverified pull request checkout")
        return (pr["head"]["repo"]["full_name"] == REPOSITORY and pr["base"]["repo"]["full_name"] == REPOSITORY
                and pr["base"]["ref"] == "main" and pr["head"]["ref"] in OWNED_BRANCHES)
    if event_type == "push":
        if not head or event.get("after") != head or event.get("ref") != ref:
            raise ValueError("Unverified push checkout")
        if ref == NATIVE_REPORT_BRANCH:
            # Permit one exact fast-forward from the checked report candidate;
            # PRs, unrelated parents, forced updates and deletes stay excluded.
            if (event.get("before") != _NATIVE_PARENT
                    or event.get("created") is not False
                    or event.get("forced") is not False or event.get("deleted") is not False
                    or not _native_reviewed_transition(head)):
                raise ValueError("Unverified native report CI start")
            return True
        if ref == MAIN_REF:
            return touches_requester_release(event, head, repository, ref)
        if ref == "refs/heads/release/ordinary-render-recovery":
            return True
        return ref.startswith("refs/heads/") and ref.removeprefix("refs/heads/") in OWNED_BRANCHES
    if event_type != "workflow_dispatch":
        raise ValueError("Unexpected CI event")
    return False


if __name__ == "__main__":
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    result = owned_ci_route(os.environ["GITHUB_EVENT_NAME"], event, os.environ["GITHUB_REPOSITORY"],
                            os.environ["GITHUB_REF"], revision)
    print("true" if result else "false")
