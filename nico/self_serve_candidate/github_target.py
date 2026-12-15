"""Resolve the canonical repository and its exact default-branch commit under one user token."""
from dataclasses import dataclass
import re

import httpx

from .github_requester_standing import Standing
from .github_standing_client import _check_installation, _object, user_headers
from .pending_intake import _REPOSITORY
from .provider_download import VerifiedSession

_TARGET_QUERY = """
query RequesterTarget($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    databaseId nameWithOwner visibility
    owner { ... on User { databaseId } ... on Organization { databaseId } }
    defaultBranchRef { target { __typename oid } }
  }
}
"""
_PINNED_QUERY = """
query RequesterCommit($owner: String!, $name: String!, $commit: GitObjectID!) {
  repository(owner: $owner, name: $name) {
    databaseId nameWithOwner visibility
    owner { ... on User { databaseId } ... on Organization { databaseId } }
    object(oid: $commit) { __typename oid }
  }
}
"""
_COMMIT = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class VerifiedTarget:
    standing: Standing
    repository: str
    commit: str


def resolve_target(client: httpx.Client, session: VerifiedSession, *, app_id: int,
                   repository: str, reserved_commit: str | None = None) -> VerifiedTarget | None:
    """Select the unique installation of this app on this repository's owning account."""
    if (type(session) is not VerifiedSession or type(session.actor_id) is not int
            or session.actor_id <= 0 or type(app_id) is not int or app_id <= 0
            or type(repository) is not str or not _REPOSITORY.fullmatch(repository)):
        return None
    name = repository.removeprefix("https://github.com/").rstrip("/")
    owner, repo = name.split("/")
    if repo in {".", ".."}:
        return None
    try:
        headers = user_headers(session.token)
        # A single repository object binds the numeric ID and head; a second
        # lookup by mutable owner/name could point at a replacement repository.
        variables = {"owner": owner, "name": repo}
        if reserved_commit is not None:
            if type(reserved_commit) is not str or not _COMMIT.fullmatch(reserved_commit):
                return None
            variables["commit"] = reserved_commit
        result = _object(client, "POST", "/graphql", headers, json={
            "query": _PINNED_QUERY if reserved_commit is not None else _TARGET_QUERY, "variables": variables,
        })
        if "errors" in result:
            return None
        record = result["data"]["repository"]
        # The ordinary intake acquires public source without provider credentials.
        if record["visibility"] != "PUBLIC":
            return None
        repo_id = record["databaseId"]
        canonical = record["nameWithOwner"]
        owner_id = record["owner"]["databaseId"]
        target = record["object"] if reserved_commit is not None else record["defaultBranchRef"]["target"]
        commit = target["oid"]
        if (type(repo_id) is not int or repo_id <= 0 or type(owner_id) is not int or owner_id <= 0
                or type(canonical) is not str or not canonical.isascii() or canonical.lower() != name.lower()
                or (reserved_commit is not None and commit != reserved_commit)
                or target["__typename"] != "Commit" or type(commit) is not str or not _COMMIT.fullmatch(commit)):
            return None

        def owned_installation(row):
            account = row.get("account")
            return isinstance(account, dict) and type(account.get("id")) is int and account["id"] == owner_id

        standing = _check_installation(
            client, headers, actor_id=session.actor_id, app_id=app_id, repository_id=repo_id,
            select_installation=owned_installation,
        )
        return VerifiedTarget(standing, canonical, commit) if standing is not None else None
    except (KeyError, TypeError, ValueError, httpx.HTTPError):
        return None
