from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from nico import production_release_gate as gate
from nico.production_release_gate import build_production_release_manifest, reconciled_proofs, safe_origin

DEFAULT_GITHUB_API = "https://api.github.com"


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _headers(token: str = "", *, github: bool = False) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "nico-production-release-gate",
    }
    if github:
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _unique(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError("ambiguous_json")
        value[key] = item
    return value


def _request_json(
    url: str,
    *,
    token: str = "",
    github: bool = False,
    timeout_seconds: int = 30,
) -> tuple[Any, dict[str, Any]]:
    request = Request(url, headers=_headers(token, github=github), method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
            status_code = int(getattr(response, "status", None) or getattr(response, "code", 0) or 0)
    except HTTPError as exc:
        return {}, {"status": "failed", "error_type": "http_error", "status_code": int(exc.code)}
    except (URLError, TimeoutError, OSError):
        return {}, {"status": "failed", "error_type": "network_error", "status_code": None}
    try:
        value = json.loads(raw or "{}", object_pairs_hook=_unique)
    except json.JSONDecodeError:
        return {}, {"status": "failed", "error_type": "invalid_json", "status_code": status_code}
    return value, {"status": "ok", "status_code": status_code}


def _github_url(api_base: str, repository: str, suffix: str) -> str:
    owner_repo = "/".join(quote(part, safe="") for part in repository.split("/", 1))
    return f"{api_base.rstrip('/')}/repos/{owner_repo}/{suffix.lstrip('/')}"


def collect_github_evidence(
    repository: str,
    expected_sha: str,
    *,
    token: str,
    api_base: str = DEFAULT_GITHUB_API,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    if api_base != DEFAULT_GITHUB_API or repository != "BoneManTGRM/NICO":
        raise ValueError("release_repository_mismatch")
    repo, repo_status = _request_json(
        _github_url(api_base, repository, ""),
        token=token,
        github=True,
        timeout_seconds=timeout_seconds,
    )
    repo_payload = repo if isinstance(repo, dict) else {}
    default_branch = str(repo_payload.get("default_branch") or "main")
    ref, ref_status = _request_json(
        _github_url(api_base, repository, f"git/ref/heads/{quote(default_branch, safe='')}") ,
        token=token,
        github=True,
        timeout_seconds=timeout_seconds,
    )
    ref_payload = ref if isinstance(ref, dict) else {}
    main_head_sha = str((ref_payload.get("object") or {}).get("sha") or "") if isinstance(ref_payload.get("object"), dict) else ""

    if (repo_status["status_code"] != 200 or ref_status["status_code"] != 200
            or repo_payload.get("id") != 1282576027 or repo_payload.get("full_name") != repository
            or repo_payload["owner"]["id"] != 235159333 or repo_payload["default_branch"] != "main"
            or ref_payload["ref"] != "refs/heads/main" or ref_payload["object"]["type"] != "commit"):
        raise ValueError("release_identity")

    def complete(suffix, field):
        rows, seen, total = [], set(), None
        for page in range(1, 11):  # Actions filters expose at most 1,000 results.
            url = _github_url(api_base, repository, suffix + f"per_page=100&page={page}")
            body, meta = _request_json(url, token=token, github=True, timeout_seconds=timeout_seconds)
            if (meta["status_code"] != 200 or not isinstance(body[field], list)
                    or type(body["total_count"]) is not int
                    or (total is not None and body["total_count"] != total)
                    or (field == "statuses" and body["sha"] != expected_sha)):
                raise ValueError("release_page_drift")
            total = body["total_count"]
            for row in body[field]:
                ident = row["id"]
                if (type(ident) is not int or ident <= 0 or ident in seen
                        or (field != "statuses" and row["head_sha"] != expected_sha)):
                    raise ValueError("release_item_drift")
                seen.add(ident)
                rows.append(row)
            if len(rows) == total:
                return {field: rows}, dict(meta, pages=page)
            if len(body[field]) != 100 or len(rows) > total:
                break
        raise ValueError("incomplete_release_inventory")

    sha = quote(expected_sha, safe="")
    runs, runs_status = complete(f"actions/runs?head_sha={sha}&", "workflow_runs")
    checks, checks_status = complete(f"commits/{sha}/check-runs?", "check_runs")
    statuses, statuses_status = complete(f"commits/{sha}/status?", "statuses")
    runs_payload = runs if isinstance(runs, dict) else {}
    checks_payload = checks if isinstance(checks, dict) else {}
    statuses_payload = statuses if isinstance(statuses, dict) else {}
    return {
        "default_branch": default_branch,
        "main_head_sha": main_head_sha,
        "workflow_runs": runs_payload.get("workflow_runs") if isinstance(runs_payload.get("workflow_runs"), list) else [],
        "check_runs": checks_payload.get("check_runs") if isinstance(checks_payload.get("check_runs"), list) else [],
        "commit_statuses": statuses_payload.get("statuses") if isinstance(statuses_payload.get("statuses"), list) else [],
        "collection": {
            "repository": repo_status,
            "main_ref": ref_status,
            "workflow_runs": runs_status,
            "check_runs": checks_status,
            "commit_statuses": statuses_status,
        },
    }


def collect_deployment_evidence(
    backend_url: str,
    frontend_url: str,
    *,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    backend_origin = safe_origin(backend_url)
    frontend_origin = safe_origin(frontend_url)
    backend, backend_status = _request_json(
        f"{backend_origin}/operations/readiness" if backend_origin else "invalid://backend",
        timeout_seconds=timeout_seconds,
    )
    frontend, frontend_status = _request_json(
        f"{frontend_origin}/api/deployment" if frontend_origin else "invalid://frontend",
        timeout_seconds=timeout_seconds,
    )
    return {
        "backend": backend if isinstance(backend, dict) else {},
        "frontend": frontend if isinstance(frontend, dict) else {},
        "collection": {
            "backend_readiness": backend_status,
            "frontend_deployment": frontend_status,
        },
    }


def _confirmed_object(
    collection: str, expected: dict[str, str], *, transcript,
) -> tuple[int | None, str | None]:
    """Decode a retained creation transcript. No token, body or HTTP transport."""
    object_id = None
    try:
        body, result = transcript(collection)
        value = body.get("id") if isinstance(body, dict) else None
        if type(value) is int and value > 0:
            object_id = value
        if result.get("status") != "ok" or result.get("status_code") != 201:
            return object_id, "creation_unconfirmed"
        if object_id is None:
            return None, "invalid_id"
        url = f"{collection}/{object_id}"
        required = {**expected, "url": url}
        # Status responses may omit environment, but cannot override production.
        if body.get("environment", "production") != "production":
            return object_id, "identity_mismatch"
        # A missing field can be recovered. A contrary assertion cannot.
        if any(body[key] != val for key, val in required.items() if key in body):
            return object_id, "identity_mismatch"
        if not required.keys() <= body.keys():
            body, result = transcript(url)
            if result.get("status") != "ok" or result.get("status_code") != 200:
                return object_id, "readback_unavailable"
            if (not isinstance(body, dict) or type(body.get("id")) is not int
                    or body["id"] != object_id or body.get("environment", "production") != "production"
                    or any(body.get(k) != v for k, v in required.items())):
                return object_id, "readback_mismatch"
        return object_id, None
    except (OSError, HTTPException, ValueError):
        return object_id, "response_unavailable"


def record_last_known_good(
    *,
    repository: str,
    release_sha: str,
    frontend_url: str,
    backend_url: str,
    release_identity_sha256: str,
    manifest_proofs: dict[str, Any],
    token: str,
    api_base: str = DEFAULT_GITHUB_API,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    if not token:
        return {"status": "blocked", "error_type": "github_token_missing"}
    if api_base != DEFAULT_GITHUB_API or repository != "BoneManTGRM/NICO" or not manifest_proofs:
        return {"status": "blocked", "error_type": "unverified_production_proofs"}
    # Legacy diagnostic only. Even an exact match cannot write.
    current = collect_github_evidence(repository, release_sha, token=token, timeout_seconds=timeout_seconds)
    proofs = reconciled_proofs(repository, release_sha, current["workflow_runs"])
    if not proofs or proofs != manifest_proofs or current["main_head_sha"] != release_sha:
        return {"status": "blocked", "error_type": "production_proof_drift"}
    return {"status": "blocked", "error_type": "independent_writer_required"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(allow_abbrev=False, description="Fail-closed NICO production release gate.")
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY", ""))
    parser.add_argument("--sha", default=os.getenv("GITHUB_SHA", ""))
    parser.add_argument("--backend-url", default=os.getenv("NICO_PRODUCTION_API_URL", ""))
    parser.add_argument("--frontend-url", default=os.getenv("NICO_PRODUCTION_FRONTEND_URL", ""))
    parser.add_argument("--github-api", default=os.getenv("GITHUB_API_URL", DEFAULT_GITHUB_API))
    parser.add_argument("--output", default="release-manifest.json")
    parser.add_argument("--timeout", type=int, default=30)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record-deployment", action="store_true",
                      help="Retired inline write mode. Always blocks.")
    mode.add_argument("--verify-recorded-deployment", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    token = os.getenv("GITHUB_TOKEN", "").strip()
    collection_errors: dict[str, Any] = {}
    try:
        github = collect_github_evidence(
            args.repository,
            args.sha,
            token=token,
            api_base=args.github_api,
            timeout_seconds=max(5, args.timeout),
        )
    except Exception:
        github = {"main_head_sha": "", "workflow_runs": [], "check_runs": [], "commit_statuses": [], "collection": {}}
        collection_errors["github"] = "collection_failed"
    try:
        deployments = collect_deployment_evidence(
            args.backend_url,
            args.frontend_url,
            timeout_seconds=max(5, args.timeout),
        )
    except Exception:
        deployments = {"backend": {}, "frontend": {}, "collection": {}}
        collection_errors["deployments"] = "collection_failed"

    manifest = build_production_release_manifest(
        repository=args.repository,
        expected_sha=args.sha,
        main_head_sha=str(github.get("main_head_sha") or ""),
        workflow_runs=github.get("workflow_runs") if isinstance(github.get("workflow_runs"), list) else [],
        check_runs=github.get("check_runs") if isinstance(github.get("check_runs"), list) else [],
        commit_statuses=github.get("commit_statuses") if isinstance(github.get("commit_statuses"), list) else [],
        backend_readiness=deployments.get("backend") if isinstance(deployments.get("backend"), dict) else {},
        frontend_deployment=deployments.get("frontend") if isinstance(deployments.get("frontend"), dict) else {},
        backend_url=args.backend_url,
        frontend_url=args.frontend_url,
    )
    manifest["collection"] = {
        "github": github.get("collection") if isinstance(github.get("collection"), dict) else {},
        "deployments": deployments.get("collection") if isinstance(deployments.get("collection"), dict) else {},
        "errors": collection_errors,
    }

    if manifest.get("release_ready") is True:
        # No candidate checkout can commission an issuer or publish its own
        # deployment. Keep legacy write invocations visibly blocked.
        def read_github(url):
            data, meta = _request_json(url, token=token, github=True,
                                       timeout_seconds=max(5, args.timeout))
            if meta.get("status") != "ok" or meta.get("status_code") != 200:
                raise ValueError("readback")
            return data

        try:
            from nico.production_release_protected_reader import verify_recorded_edition
            if (not args.verify_recorded_deployment or args.record_deployment
                    or args.github_api != DEFAULT_GITHUB_API or not token or collection_errors
                    or args.repository != "BoneManTGRM/NICO" or github["default_branch"] != "main"
                    or args.sha != manifest["release_sha"] or github["main_head_sha"] != args.sha
                    or "Spanish Comprehensive Production Proof" not in gate.REQUIRED_WORKFLOWS):
                raise ValueError("read_only_gate")
            manifest["last_known_good_record"] = verify_recorded_edition(manifest, get=read_github)
        except Exception:
            manifest["last_known_good_record"] = {
                "status": "blocked", "error_type": "protected_record_unverified",
            }
        if manifest["last_known_good_record"].get("status") != "recorded":
            manifest["status"] = "blocked"
            manifest["release_ready"] = False
            manifest["last_known_good_eligible"] = False
            manifest.setdefault("blockers", []).append("last_known_good_record")
            manifest["next_action"] = "Hold. Reconcile independent authorization and recording. Do not retry."
    else:
        manifest["last_known_good_record"] = {"status": "not_recorded", "reason": "release_gate_blocked"}

    if manifest["last_known_good_record"].get("status") == "recorded":
        manifest["next_action"] = "Independent edition verified. No further recording action."
    manifest.pop("manifest_sha256", None)
    manifest["manifest_sha256"] = _canonical_hash(manifest)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0 if manifest.get("release_ready") is True else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
