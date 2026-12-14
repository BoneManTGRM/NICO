"""Fail closed unless GitHub recorded the scoped owner approval for this run."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

REPO = "BoneManTGRM/NICO"
REPO_ID = 1282576027
REF = "refs/heads/release/native-report-seals"
WORKFLOW = ".github/workflows/cpp-worker-boundary-qualification.yml"
ENVIRONMENT = "nico-native-image-promotion"
SOURCE_RUN = 49180871522
SOURCE_ARTIFACT = 16704027155
SOURCE_SHA = "5c47a0851ee7377c03541851f70f0853e9995587"
HANDOFF = "bcdc27bae88994b1d36a9b8b34034018dbfa8f0cdb532684289876e080411101"
PACKAGE = "ghcr.io/bonemantgrm/nico/assessment-cppcheck"
API = "https://api.github.com/repos/" + REPO


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect rejected", headers, fp)


def _get(opener, path, token):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
        "User-Agent": "nico-retained-worker-release", "X-GitHub-Api-Version": "2022-11-28",
    })
    with opener.open(req, timeout=12) as response:
        raw = response.read(512 * 1024 + 1)
        if response.status != 200 or len(raw) > 512 * 1024 or response.headers.get("Link"):
            raise ValueError("review_history_unavailable")
    return json.loads(raw)


def authorize(environ):
    run_id = environ.get("GITHUB_RUN_ID", "")
    controller = environ.get("GITHUB_SHA", "")
    expected_context = {
        "GITHUB_REPOSITORY": REPO, "GITHUB_REPOSITORY_ID": str(REPO_ID),
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": REF,
        "GITHUB_REF_PROTECTED": "true", "RUNNER_ENVIRONMENT": "github-hosted",
        "GITHUB_RUN_ATTEMPT": "1", "GITHUB_JOB": "promote-retained-image",
        "GITHUB_WORKFLOW_REF": REPO + "/" + WORKFLOW + "@" + REF,
        "GITHUB_WORKFLOW_SHA": controller,
    }
    if (
        not re.fullmatch(r"[1-9][0-9]{0,19}", run_id)
        or not re.fullmatch(r"[a-f0-9]{40}", controller)
        or any(environ.get(k) != v for k, v in expected_context.items())
        or environ.get("NICO_APPROVED_IMAGE_PROMOTION_RUN") != run_id
    ):
        raise ValueError("promotion_not_armed_for_this_run")
    token = environ.pop("NICO_PROMOTION_REVIEW_READ_TOKEN", "")
    if not re.fullmatch(r"[!-~]{1,2048}", token):
        raise ValueError("review_token_unavailable")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    repo = _get(opener, "", token)
    user = repo.get("owner", {})
    if repo.get("id") != REPO_ID or user.get("type") != "User" or type(user.get("id")) is not int:
        raise ValueError("repository_owner_unverified")
    run = _get(opener, f"/actions/runs/{run_id}", token)
    if (
        run.get("id") != int(run_id) or run.get("run_attempt") != 1
        or run.get("event") != "workflow_dispatch" or run.get("head_sha") != controller
        or run.get("head_branch") != REF.removeprefix("refs/heads/")
        or run.get("path") not in {WORKFLOW, WORKFLOW + "@" + REF}
        or run.get("head_repository", {}).get("id") != REPO_ID
    ):
        raise ValueError("publisher_run_mismatch")
    history = _get(opener, f"/actions/runs/{run_id}/approvals", token)
    scope = f"Promote artifact {SOURCE_ARTIFACT} handoff {HANDOFF} to {PACKAGE}"
    if not isinstance(history, list) or len(history) > 50:
        raise ValueError("malformed_review_history")
    scoped = [
        row for row in history if isinstance(row, dict)
        and any(isinstance(e, dict) and e.get("name") == ENVIRONMENT for e in row.get("environments", []))
    ]
    if (
        len(scoped) != 1 or scoped[0].get("state") != "approved"
        or scoped[0].get("user", {}).get("id") != user["id"]
        or scoped[0].get("comment") != scope
    ):
        raise ValueError("exact_owner_review_missing")
    return {
        "schema": "nico.exact-native-promotion-approval.v1",
        "source_sha": SOURCE_SHA, "source_run_id": SOURCE_RUN, "artifact_id": SOURCE_ARTIFACT,
        "handoff_sha256": HANDOFF, "destination": PACKAGE, "publisher_run_id": int(run_id),
        "controller_sha": controller, "approver_user_id": user["id"],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(authorize(os.environ), sort_keys=True))
    except (ValueError, OSError, TypeError, AttributeError):
        raise SystemExit("Retained-image promotion authorization unavailable; no registry action.") from None
