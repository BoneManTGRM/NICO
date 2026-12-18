"""Select the owned requester CI route from Actions metadata and the checked-out Git range."""
from __future__ import annotations

import json
import os
import re
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

REPOSITORY = "BoneManTGRM/NICO"
MAIN_REF = "refs/heads/main"
ORDINARY_STAGING_REF = "refs/heads/staging/ordinary-reviewer-9de5b92a"
OWNED_BRANCHES = {
    "release/declared-python-v2",
    "release/ordinary-private-delivery",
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
        if ref == MAIN_REF:
            return touches_requester_release(event, head, repository, ref)
        if ref in ("refs/heads/release/ordinary-render-recovery",
                   ORDINARY_STAGING_REF):
            return True
        return ref.startswith("refs/heads/") and ref.removeprefix("refs/heads/") in OWNED_BRANCHES
    if event_type != "workflow_dispatch":
        raise ValueError("Unexpected CI event")
    inputs = event.get("inputs")
    expected = inputs.get("expected_staging_sha") if isinstance(inputs, dict) else None
    if ref == ORDINARY_STAGING_REF or expected:
        if (ref != ORDINARY_STAGING_REF or event.get("ref") not in (ref, ref.removeprefix("refs/heads/"))
                or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{40}", expected)
                or expected != head or os.environ.get("GITHUB_SHA") != head):
            raise ValueError("Unverified Ordinary staging dispatch")
        return True
    return False


if __name__ == "__main__":
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    result = owned_ci_route(os.environ["GITHUB_EVENT_NAME"], event, os.environ["GITHUB_REPOSITORY"],
                            os.environ["GITHUB_REF"], revision)
    print("true" if result else "false")
