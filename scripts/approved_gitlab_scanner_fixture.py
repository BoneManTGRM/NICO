"""Only a protected NICO approval can enroll the prepared two-commit GitLab fixture."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re

CONFIG = Path("config/approved_gitlab_scanner_fixture.json")
FIXTURE_COMMIT = "39612f16ae23bc5d45da99f7883cd1eb93cbde41"
FIXTURE_ROOT = "0ec5f523b0b7888e7c0088261a128487ae21efb3"


@dataclass(frozen=True)
class GitLabFixture:
    path_with_namespace: str
    project_id: int
    namespace_id: int
    commit_sha: str
    root_sha: str

    @property
    def repository(self) -> str:
        return f"gitlab.com/{self.path_with_namespace}"


def read_fixture(path: Path) -> GitLabFixture | None:
    record = json.loads(path.read_text(encoding="utf-8"))
    if record is None:
        return None
    required = {"path_with_namespace", "project_id", "namespace_id", "commit_sha", "root_sha"}
    if not isinstance(record, dict) or set(record) != required:
        raise ValueError("GitLab fixture approval requires the exact project path, both numeric IDs, and both commits")
    for field in ("project_id", "namespace_id"):
        if type(record[field]) is not int or record[field] <= 0:
            raise ValueError(f"Invalid GitLab fixture {field}")
    # A canonical GitLab path cannot supply a host, protocol, userinfo, option, query or ref.
    segment = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
    path_with_namespace = record["path_with_namespace"]
    if not isinstance(path_with_namespace, str) or not re.fullmatch(rf"(?:{segment}/)+{segment}", path_with_namespace):
        raise ValueError("Invalid GitLab fixture path_with_namespace")
    if (record["commit_sha"], record["root_sha"]) != (FIXTURE_COMMIT, FIXTURE_ROOT):
        raise ValueError("GitLab fixture approval does not match the inspected two-commit history")
    return GitLabFixture(**record)


def approval_state(candidate_path: Path, protected_path: Path) -> tuple[str, GitLabFixture | None]:
    candidate = read_fixture(candidate_path)
    # The protected file is absent when the PR first introduces the empty allowlist.
    protected = read_fixture(protected_path) if protected_path.exists() else None
    if candidate != protected:
        return "pending_change", None
    if protected is None:
        return "unconfigured", None
    return "approved", protected


def verify_project(fixture: GitLabFixture) -> None:
    import httpx

    with httpx.Client(trust_env=False, follow_redirects=False, timeout=20) as client:
        response = client.get(f"https://gitlab.com/api/v4/projects/{fixture.project_id}")
        response.raise_for_status()
        project = response.json()
    expected = {
        "id": fixture.project_id,
        "path_with_namespace": fixture.path_with_namespace,
        "web_url": f"https://{fixture.repository}",
        "http_url_to_repo": f"https://{fixture.repository}.git",
        "visibility": "public",
    }
    identity_matches = all(project.get(field) == value for field, value in expected.items())
    if not identity_matches or project["namespace"]["id"] != fixture.namespace_id:
        raise ValueError("GitLab project identity or visibility no longer matches the protected approval")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protected-checkout", type=Path, required=True)
    args = parser.parse_args()
    if not (args.protected_checkout / ".git").exists():
        raise ValueError("Protected NICO checkout is required")
    state, _ = approval_state(CONFIG, args.protected_checkout / CONFIG)
    print(f"state={state}")


if __name__ == "__main__":
    main()
