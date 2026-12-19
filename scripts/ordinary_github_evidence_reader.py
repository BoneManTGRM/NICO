"""Read-only GitHub adapter for NICO's private merge-verdict draft.

Only a protected publisher caller supplies the admission and short-lived
credentials for App 6298756 / Installation 194858508. This module does not
create tokens or keys, execute candidate code, or publish check runs.
"""
import base64
import binascii
import json
import re
from time import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ordinary_merge_verdict import EvidenceVerdict, MergeAdmission, verify

_API = "https://api.github.com"
_REPO = "BoneManTGRM/NICO"
_REPO_ID = 1282576027
_REF = re.compile(r"release/ordinary-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_PREFIX = "/repos/" + _REPO
_APP_ID = 6298756
_INSTALLATION_ID = 194858508
_OWNER_ID = 235159333
_PERMISSIONS = {"actions": "read", "checks": "write", "contents": "read",
                "metadata": "read", "pull_requests": "read"}
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_.-]+\.(?:yml|yaml)\Z")
_BEARER = re.compile(r"[A-Za-z0-9_.-]{16,8192}\Z")
_MAX_JSON = 6 * 1024 * 1024
_REST_VERSION = "2026-03-10"


class ReadbackDenied(Exception):
    """Failure code only; never expose tokens, provider bodies, or report content."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReadbackDenied("duplicate-json-field")
        result[key] = value
    return result


def _read(opener, path, bearer, **query):
    if not _BEARER.fullmatch(bearer):
        raise ReadbackDenied("invalid-credential-shape")
    url = _API + path + ("?" + urlencode(query) if query else "")
    req = Request(url, method="GET", headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + bearer,
        "X-GitHub-Api-Version": _REST_VERSION,
        "User-Agent": "NICO-Ordinary-Release-Reader/1",
    })
    try:
        with opener.open(req, timeout=15) as reply:
            if reply.status != 200 or reply.geturl() != url:
                raise ReadbackDenied("unexpected-response")
            if not reply.headers.get_content_type().endswith("json"):
                raise ReadbackDenied("unexpected-content-type")
            if reply.headers.get("Link", "").find('rel="next"') >= 0:
                raise ReadbackDenied("evidence-exceeds-one-page")
            payload = reply.read(_MAX_JSON + 1)
    except HTTPError as exc:
        raise ReadbackDenied(f"github-http-{exc.code}") from None
    except (OSError, URLError):
        raise ReadbackDenied("github-read-unavailable") from None
    if len(payload) > _MAX_JSON:
        raise ReadbackDenied("response-over-limit")
    try:
        value = json.loads(payload, object_pairs_hook=_unique_fields)
    except (UnicodeError, ValueError):
        raise ReadbackDenied("invalid-json") from None
    if type(value) is not dict:
        raise ReadbackDenied("unexpected-response-shape")
    return value


def _bounded_page(value, label, expected_count):
    items = value.get(label)
    if (type(items) is not list or type(value.get("total_count")) is not int
            or value["total_count"] != expected_count or len(items) != expected_count):
        raise ReadbackDenied("unexpected-or-incomplete-" + label)
    return value


def _workflow_blob(value, expected_path):
    if (value.get("type") != "file" or value.get("path") != expected_path
            or value.get("encoding") != "base64" or not _HEX40.fullmatch(value.get("sha", ""))
            or type(value.get("size")) is not int or not 0 < value["size"] <= 262_144):
        raise ReadbackDenied("unexpected-workflow-blob")
    try:
        data = base64.b64decode("".join(value["content"].split()), validate=True)
    except (AttributeError, KeyError, TypeError, ValueError, binascii.Error):
        raise ReadbackDenied("unreadable-workflow-blob") from None
    if len(data) != value["size"]:
        raise ReadbackDenied("workflow-blob-size-mismatch")
    return data


def read_and_verify(admission: MergeAdmission, *, app_jwt: str,
                    installation_token: str) -> EvidenceVerdict:
    """Collect a bounded snapshot and hand it to the protected comparator.

    The combined evidence must be revalidated before any separately authorized
    write. The publisher must independently prove workflow execution context,
    exact expected build modes, and replay protections before deployment.
    """
    p = admission
    if (not isinstance(p, MergeAdmission) or not isinstance(p.merge, str)
            or not _HEX40.fullmatch(p.merge) or not isinstance(p.workflow_path, str)
            or not _WORKFLOW.fullmatch(p.workflow_path) or type(p.pr) is not int or p.pr < 1
            or type(p.run_id) is not int or p.run_id < 1 or type(p.attempt) is not int
            or p.attempt != 1 or not isinstance(p.ref, str) or not _REF.fullmatch(p.ref)
            or type(p.expires_at_epoch) is not int or time() >= p.expires_at_epoch):
        return EvidenceVerdict(False, ("invalid-reader-admission",))
    try:
        opener = build_opener(_NoRedirect())
        app = _read(opener, "/app", app_jwt)
        install = _read(opener, f"/app/installations/{_INSTALLATION_ID}", app_jwt)
        if (app["id"] != _APP_ID or install["app_id"] != _APP_ID
                or install["id"] != _INSTALLATION_ID
                or install["account"]["id"] != _OWNER_ID
                or install["account"]["login"] != "BoneManTGRM"
                or install["repository_selection"] != "selected"
                or install.get("suspended_at") is not None
                or install["permissions"] != _PERMISSIONS):
            raise ReadbackDenied("app-or-installation-policy-mismatch")

        def repo(suffix, **query):
            return _read(opener, _PREFIX + suffix, installation_token, **query)

        repos = _bounded_page(_read(opener, "/installation/repositories",
                                   installation_token, per_page=100), "repositories", 1)
        install_view = {**install, "repositories": [
            row["full_name"] for row in repos["repositories"]]}
        if (install_view["repositories"] != [_REPO]
                or repos["repositories"][0]["id"] != _REPO_ID):
            raise ReadbackDenied("installation-not-nico-only")

        pr_path = f"/pulls/{p.pr}"
        ref_name = "refs/heads/" + p.ref
        ref_path = "/git/" + quote(ref_name, safe="/")

        def require_exact_ref():
            view = repo(ref_path)
            if (view["ref"] != ref_name or view["object"]["type"] != "commit"
                    or view["object"]["sha"] != p.merge):
                raise ReadbackDenied("verification-ref-drift")

        require_exact_ref()
        before = repo(pr_path)
        merge = repo(f"/git/commits/{p.merge}")
        path = quote(p.workflow_path, safe="/")
        workflow = _workflow_blob(repo("/contents/" + path, ref=p.merge), p.workflow_path)
        latest_path = f"/actions/runs/{p.run_id}"
        latest_before = repo(latest_path)
        run_path = latest_path + f"/attempts/{p.attempt}"
        run = repo(run_path)
        if (run["id"] != p.run_id or run["run_attempt"] != p.attempt
                or run["status"] != "completed" or type(run["check_suite_id"]) is not int
                or run["check_suite_id"] < 1):
            raise ReadbackDenied("wrong-or-pending-attempt")
        jobs = _bounded_page(repo(run_path + "/jobs", per_page=100), "jobs", 15)
        checks = _bounded_page(repo(f"/check-suites/{run['check_suite_id']}/check-runs",
                                    filter="all", per_page=100), "check_runs", 15)
        after = repo(pr_path)
        require_exact_ref()
        latest_after = repo(latest_path)
        if time() >= p.expires_at_epoch:
            raise ReadbackDenied("review-authorization-expired")
        return verify(p, pull_before=before, pull_after=after, merge_commit=merge,
                      workflow_bytes=workflow, run=run, jobs_page=jobs,
                      checks_page=checks, installation=install_view,
                      latest_before=latest_before, latest_after=latest_after)
    except ReadbackDenied as exc:
        return EvidenceVerdict(False, (str(exc),))
    except (AttributeError, KeyError, TypeError, ValueError):
        return EvidenceVerdict(False, ("malformed-github-evidence",))

