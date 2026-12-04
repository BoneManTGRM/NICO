"""Corroborate one original GitHub Actions dispatch after an interrupted HTTP response."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import re
import time

import requests

from nico.assessment_worker_auth import WORKFLOW
from nico.assessment_worker_consumer import _unique_object
from nico.assessment_worker_launch import read_response


_API = "https://api.github.com"
_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}


def _positive(value):
    return type(value) is int and 0 < value < 10**20


def verifier(challenge):
    if not isinstance(challenge, str) or not re.fullmatch(r"[0-9a-f]{64}", challenge):
        raise ValueError("worker_dispatch_correlation_invalid")
    return hashlib.sha256(bytes.fromhex(challenge)).hexdigest()


def claim_proof(key, job_id, release, worker):
    return hmac.digest(bytes.fromhex(key), (job_id + "/" + release + "/" + worker).encode(), "sha256").hex()


def _get(session, path, token, deadline, *, params=None):
    if time.monotonic() >= deadline:
        raise ValueError("worker_dispatch_metadata_timeout")
    with session.get(_API + path, headers={**_HEADERS, "Authorization": "Bearer " + token},
                     params=params, stream=True, allow_redirects=False, timeout=(2, 3)) as reply:
        return json.loads(read_response(reply, limit=1024 * 1024, deadline=deadline), object_pairs_hook=_unique_object)


@contextmanager
def _metadata(repository, repo_id, mode):
    from nico.assessment_worker_dispatch import _dispatch_token

    if (not isinstance(repository, str) or not isinstance(repo_id, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", repository)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", repo_id)):
        raise ValueError("worker_dispatch_repository_invalid")
    with requests.Session() as session:
        session.trust_env = False
        deadline = time.monotonic() + 10
        token = _dispatch_token(repository, repo_id, mode, session, _HEADERS, None)
        if not token:
            raise ValueError("worker_dispatch_metadata_unavailable")
        yield session, token, deadline


def _dispatch_actor(session, token, mode, deadline):
    if mode == "server_token":
        actor = _get(session, "/user", token, deadline)
        if actor.get("type") != "User":
            raise ValueError("worker_dispatch_actor_unverified")
    else:
        from nico.github_app_auth import build_github_app_jwt

        app_jwt, _ = build_github_app_jwt()
        if not app_jwt:
            raise ValueError("worker_dispatch_actor_unverified")
        app = _get(session, "/app", app_jwt, deadline)
        slug = app.get("slug", "")
        if (not _positive(app.get("id")) or str(app["id"]) != os.getenv("NICO_GITHUB_APP_ID")
                or not re.fullmatch(r"[A-Za-z0-9-]{1,100}", slug)):
            raise ValueError("worker_dispatch_actor_unverified")
        login = slug + "[bot]"
        actor = _get(session, "/users/" + login, token, deadline)
        if actor.get("type") != "Bot" or str(actor.get("login", "")).lower() != login.lower():
            raise ValueError("worker_dispatch_actor_unverified")
    if not _positive(actor.get("id")):
        raise ValueError("worker_dispatch_actor_unverified")
    return actor["id"]


def _workflow_row(row, workflow, repository):
    return (row.get("workflow_id") == workflow and type(row.get("workflow_id")) is int
            and _positive(row.get("run_number")) and _positive(row.get("id"))
            and row.get("repository", {}).get("id") == int(repository)
            and type(row["repository"]["id"]) is int)


def observe_before_dispatch(repository, repo_id, mode):
    """This observation precedes the durable reservation and single submission."""
    with _metadata(repository, repo_id, mode) as (session, token, deadline):
        path = "/repos/" + repository + "/actions/workflows/"
        workflow = _get(session, path + "assessment-worker.yml", token, deadline)
        if workflow.get("path") != WORKFLOW or not _positive(workflow.get("id")):
            raise ValueError("worker_dispatch_workflow_unverified")
        workflow_id = workflow["id"]
        actor = _dispatch_actor(session, token, mode, deadline)
        page = _get(session, path + str(workflow_id) + "/runs", token, deadline, params={"per_page": 1})
        count, rows = page["total_count"], page["workflow_runs"]
        if type(count) is not int or count < 0 or not isinstance(rows, list) or len(rows) != min(count, 1):
            raise ValueError("worker_dispatch_sequence_unverified")
        if rows and not _workflow_row(rows[0], workflow_id, repo_id):
            raise ValueError("worker_dispatch_sequence_unverified")
        return {"workflow_id": workflow_id, "actor_id": actor, "after_number": rows[0]["run_number"] if rows else 0}


def observed_original(job, worker, actor_id):
    dispatch = job["dispatch"]
    anchor = dispatch["recovery"]
    repo_id = dispatch["repository_id"]
    parts = worker.split(":")
    if (len(parts) != 4 or parts[:2] != ["github", repo_id] or parts[3] != "1"
            or not re.fullmatch(r"[1-9][0-9]{0,19}", parts[2]) or actor_id != str(anchor["actor_id"])):
        return False
    run_id = int(parts[2])
    workflow = anchor["workflow_id"]
    with _metadata(dispatch["repository"], repo_id, dispatch["authentication_mode"]) as (session, token, deadline):
        api = "/repos/" + dispatch["repository"] + "/actions/"
        run = _get(session, api + "runs/" + str(run_id) + "/attempts/1", token, deadline)
        title = "Assessment worker " + job["job_id"]
        if (not _workflow_row(run, workflow, repo_id) or run["id"] != run_id or run["run_attempt"] != 1
                or run.get("path") != WORKFLOW or run.get("display_title") != title
                or run.get("event") != "workflow_dispatch" or run.get("head_branch") != "main"
                or run.get("head_sha") != job["identity"]["release_revision"]
                or run.get("head_repository", {}).get("id") != int(repo_id)
                or any(run.get(key, {}).get("id") != anchor["actor_id"] for key in ("actor", "triggering_actor"))):
            return False
        # Establish a contiguous range from the pre-submission observation
        # through the newest visible run. A copied input or duplicate job title
        # leaves the reservation unresolved, even when both actors match.
        number = run["run_number"]
        after = anchor["after_number"]
        if type(after) is not int or not 0 < number - after <= 100:
            return False
        seen = set()
        ids = set()
        through = None
        for page in (1, 2, 3):
            rows = _get(session, api + "workflows/" + str(workflow) + "/runs", token, deadline,
                        params={"per_page": 50, "page": page})["workflow_runs"]
            if (not isinstance(rows, list) or not 0 < len(rows) <= 50
                    or not all(_workflow_row(row, workflow, repo_id) for row in rows)):
                return False
            if through is None:
                through = max(row["run_number"] for row in rows)
                if not number <= through <= after + 100:
                    return False
            for item in rows:
                sequence = item["run_number"]
                if after < sequence <= through:
                    if (sequence in seen or item["id"] in ids or not isinstance(item.get("display_title"), str)
                            or (sequence == number) != (item["id"] == run_id)
                            or (sequence == number) != (item["display_title"] == title)):
                        return False
                    seen.add(sequence)
                    ids.add(item["id"])
            if len(seen) == through - after:
                return {"run_id": run_id, "attempt": 1, "number": number, "workflow_id": workflow,
                        "actor_id": anchor["actor_id"], "repository_id": repo_id,
                        "release_revision": run["head_sha"], "observed_through": through}
            if len(rows) < 50:
                break
    return False
