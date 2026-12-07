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


def assessment_binding(source, scan_id, snapshot_id, customer_id, project_id, inventory):
    """Common schema for capture in the worker and independent reconstruction at issuance."""
    return {**{key: source[key] for key in ("repository", "repository_id", "commit_sha", "tree_sha", "run_id")},
            "scan_id": scan_id, "snapshot_id": snapshot_id, "customer_id": customer_id,
            "project_id": project_id, **inventory}


def checkout_requester_scan(job, workspace, env):
    """Check the numeric GitHub identity around the exact-ancestry fetch, before any analyzer runs."""
    from nico.scanner_determinism_v1 import clone_repository_at_snapshot
    from nico.snapshot_scanner_worker import _git

    receipt = job["requester_source"]
    commit = job["snapshot_commit_sha"]
    source = source_receipt({**job, "commit_sha": commit, "requester_github_repository_id": receipt["repository_id"]},
                            commit, receipt["tree_sha"])
    if (receipt != source or job.get("provider_access_mode") != "anonymous_public"
            or job.get("provider_credential_used") is not False):
        raise ValueError("requester_scanner_source_mismatch")
    client = PublicRequesterGitHub(source["repository"], source["repository_id"])

    def verify_identity():
        metadata, error = client.get_repo(source["repository"])
        if error or not client.verifies(metadata):
            raise ValueError("requester_scanner_repository_unverified")
        obj, error = client.get_json(client.repo_url(source["repository"], "/git/commits/" + commit))
        if error or not isinstance(obj, dict) or obj.get("sha") != commit or obj.get("tree", {}).get("sha") != source["tree_sha"]:
            raise ValueError("requester_scanner_commit_unverified")

    verify_identity()
    # The smart HTTP endpoint uses owner/name. Disallow redirects and inherited Git
    # credentials or URL rewrites. Fetch only objects reachable from the accepted commit.
    git_env = {**env, "NICO_PROVIDER_ACCESS_MODE": "anonymous_public", "NICO_PROVIDER_CREDENTIAL_USED": "false",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
               "GIT_ALLOW_PROTOCOL": "https", "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.followRedirects",
               "GIT_CONFIG_VALUE_0": "false", "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": ""}
    path, actual, _ = clone_repository_at_snapshot(source["repository"], commit, workspace, git_env)
    if path is None or actual != commit:
        raise ValueError("requester_scanner_checkout_unverified")
    tree = _git(["git", "rev-parse", "HEAD^{tree}"], cwd=path, env=git_env, timeout=30)
    if tree.returncode or tree.stdout.strip() != source["tree_sha"]:
        raise ValueError("requester_scanner_tree_unverified")
    from nico.snapshot_execution_inputs import inventory_paths_sha256
    from nico.worker_execution import WorkerLimits, run_command

    listing = run_command(["git", "ls-tree", "-rz", "--name-only", source["tree_sha"]],
                          cwd=path, extra_env=git_env, limits=WorkerLimits(timeout_seconds=30, max_output_chars=20 * 1024 * 1024))
    if (listing.returncode or listing.timed_out or listing.output_truncated or listing.output_limit_exceeded
            or not listing.stdout.endswith("\0")
            or inventory_paths_sha256(sorted(listing.stdout[:-1].split("\0"))) != job["requester_inventory"]["source_paths_sha256"]):
        raise ValueError("requester_scanner_inventory_mismatch")
    verify_identity()
    return path, actual, []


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
