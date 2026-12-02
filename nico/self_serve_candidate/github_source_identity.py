"""Repository-ID-bound public GitHub source acquisition for accepted requester runs."""
import re
from urllib.parse import urlsplit

import httpx

from nico.hosted_assessment import GitHubAssessmentClient


_SHA = re.compile(r"[0-9a-f]{40}")


class PublicRequesterGitHub(GitHubAssessmentClient):
    """Read only the immutable GitHub repository ID accepted by requester intake."""

    def __init__(self, repository: str, repository_id: int):
        if type(repository_id) is not int or not 0 < repository_id < 2**63:
            raise ValueError("requester_github_repository_id_invalid")
        self.repository = repository
        self.repository_id = repository_id
        self.prefix = f"/repositories/{repository_id}"
        self.access_mode = "anonymous_public"
        self.credential_used = False
        self.headers = {"Accept": "application/vnd.github+json", "User-Agent": "NICO-requester-source"}

    def repo_url(self, repo: str, path: str = "") -> str:
        if repo != self.repository or (path and not path.startswith("/")):
            raise ValueError("requester_github_repository_mismatch")
        return f"https://api.github.com{self.prefix}{path}"

    def get_json(self, url, params=None):
        # Some GitHub response links use the owner/name spelling. Rebase them
        # onto the accepted numeric repository before any outbound call.
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != "api.github.com" or target.fragment:
            return None, "github_requester_source_url_invalid"
        named = "/repos/" + self.repository
        path = target.path
        if path == named or path.startswith(named + "/"):
            path = self.prefix + path[len(named):]
        if path != self.prefix and not path.startswith(self.prefix + "/"):
            return None, "github_requester_source_url_invalid"
        url = httpx.URL(target._replace(path=path).geturl())
        if url.path != self.prefix and not url.path.startswith(self.prefix + "/"):
            return None, "github_requester_source_url_invalid"
        try:
            response = httpx.get(url, params=params, headers=self.headers, timeout=25,
                                 trust_env=False, follow_redirects=False)
            if response.status_code != 200:
                return None, f"GitHub returned {response.status_code}"
            return response.json(), None
        except (ValueError, httpx.HTTPError):
            return None, "github_requester_source_unavailable"

    def verifies(self, metadata):
        return (isinstance(metadata, dict) and type(metadata.get("id")) is int
                and metadata["id"] == self.repository_id and metadata.get("full_name") == self.repository
                and metadata.get("visibility") == "public" and metadata.get("private") is False)


def source_receipt(context, commit, tree):
    ident = context["requester_github_repository_id"]
    if (type(ident) is not int or not 0 < ident < 2**63
            or context["project_id"] != f"github-repository-{ident}"
            or not _SHA.fullmatch(commit or "") or not _SHA.fullmatch(tree or "")
            or context.get("commit_sha") != commit):
        raise ValueError("requester_github_source_identity_mismatch")
    return {"provider": "github", "instance": "github.com", "visibility": "public",
            "repository_id": ident, "repository": context["repository"], "run_id": context["run_id"],
            "commit_sha": commit, "tree_sha": tree}


def source_verified(record):
    identity = record["identity"]
    stages = record["stage_results"]
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    bundle = stages["repository_and_delivery_evidence"]["repository_evidence"]
    receipt = snapshot["requester_source"]
    expected = source_receipt({**identity, "requester_github_repository_id": receipt["repository_id"]},
                              identity["commit_sha"], snapshot["tree_sha"])
    captured = bundle.get("requester_source", {})
    return (type(captured.get("repository_id")) is int and receipt == expected == captured
            and all(value.get(key) == identity[key] for value in (snapshot, bundle)
                    for key in ("run_id", "repository", "customer_id", "project_id"))
            and snapshot.get("status") == bundle.get("status") == "attached"
            and snapshot.get("exact_commit_verified") is True and snapshot.get("commit_sha") == identity["commit_sha"]
            and snapshot.get("provider") == "github" and snapshot.get("provider_instance") == "github.com"
            and snapshot.get("access_mode") == "anonymous_public" and snapshot.get("credential_used") is False
            and bundle.get("repository_provider") == "github" and bundle.get("repository_provider_instance") == "github.com"
            and bundle.get("snapshot_commit_sha") == identity["commit_sha"] and bundle.get("snapshot_tree_sha") == snapshot["tree_sha"]
            and bundle.get("snapshot_id") == snapshot.get("snapshot_id") and bool(snapshot.get("snapshot_id"))
            and bundle.get("provider_access_mode") == "anonymous_public" and bundle.get("provider_credential_used") is False)
