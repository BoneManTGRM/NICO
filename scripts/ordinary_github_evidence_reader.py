"""Read-only GitHub adapter for NICO's private merge-verdict draft.

The App adapter requires App 6298756 / Installation 194858508. Shared CI
reads carry no verdict authority by themselves. This module does not
create tokens or keys, execute candidate code, or publish check runs.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import base64
import binascii
import json
import re
from time import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ordinary_merge_verdict import EvidenceVerdict, MergeAdmission, confirmed_verdict, verify

_API = "https://api.github.com"
_REPO = "BoneManTGRM/NICO"
_REPO_ID = 1282576027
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


def api_version(path):
    # 2026-03-10 omits merge_commit_sha. Require the field on both PR reads.
    return "2022-11-28" if path == _PREFIX + "/pulls/1956" else _REST_VERSION


def _read(opener, path, bearer, **query):
    if not _BEARER.fullmatch(bearer):
        raise ReadbackDenied("invalid-credential-shape")
    url = _API + path + ("?" + urlencode(query) if query else "")
    req = Request(url, method="GET", headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + bearer,
        "X-GitHub-Api-Version": api_version(path),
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
    is_list = (path == _PREFIX + "/activity" or path.startswith(_PREFIX + "/rules/branches/")
               or path.endswith(("/comments", "/approvals")))
    if type(value) is not (list if is_list else dict):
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


# Negative checks only. The policy comes from this independent reader, never
# from a shard manifest. Locations are specific to the reviewed test sources.
_CASES = {
    (0, 'pytest-file-results-0/0106-8a2d4e8add84.xml'): (
        ('tests.test_retained_typescript_status_coverage_v1', 'test_authenticated_retained_ci_gets_ordinary_coverage_not_native_execution[clean]'),
        ('tests.test_retained_typescript_status_coverage_v1', 'test_authenticated_retained_ci_gets_ordinary_coverage_not_native_execution[errors]'),
    ),
    (0, 'pytest-file-results-0/0121-bd6a2c6eea81.xml'): (
        ('tests.test_spanish_canonical_report_parity_v87', 'test_same_canonical_package_has_exact_spanish_publication_parity'),
    ),
    (11, 'pytest-file-results-11/0107-23bf9890ea59.xml'): (
        ('tests.test_retained_ci_report_consumers', 'test_retained_provenance_renders_in_all_report_formats[en-clean]'),
        ('tests.test_retained_ci_report_consumers', 'test_retained_provenance_renders_in_all_report_formats[en-errors]'),
        ('tests.test_retained_ci_report_consumers', 'test_retained_provenance_renders_in_all_report_formats[es-MX-clean]'),
        ('tests.test_retained_ci_report_consumers', 'test_retained_provenance_renders_in_all_report_formats[es-MX-errors]'),
        ('tests.test_retained_ci_report_consumers', 'test_report_recognizes_retained_ci_without_claiming_current_execution[clean]'),
        ('tests.test_retained_ci_report_consumers', 'test_report_recognizes_retained_ci_without_claiming_current_execution[errors]'),
    ),
    (0, 'pytest-file-results-0/0113-53e894297e3a.xml'): (
        ('tests.test_scanner_tool_runners', 'test_parse_trufflehog_json_lines'),
        ('tests.test_scanner_tool_runners', 'test_parse_bandit_findings'),
    ),
    (5, 'pytest-file-results-5/0133-0585322b053d.xml'): (
        ('tests.test_typescript_native_project_diagnostics_v1', 'test_capture_requires_consistent_exit_and_fully_classified_output'),
    ),
    (1, 'pytest-file-results-1/0108-f1dd04678389.xml'): (
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[None-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[None-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_receipt-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_receipt-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_scanner-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_scanner-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[failed_scanner-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[failed_scanner-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[corrupt_bytes-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[corrupt_bytes-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_hash-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_hash-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[secondary_hash-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[secondary_hash-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_run-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_run-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_scan-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_scan-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_reference-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[wrong_reference-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[secondary_source-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[secondary_source-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[stale_receipt-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[stale_receipt-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[prepared_input_changed-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[prepared_input_changed-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[unsupported_inapplicability-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[unsupported_inapplicability-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[excluded-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[excluded-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[unexecuted-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[unexecuted-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[timed_out-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[timed_out-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[source_checkout_verified-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[source_checkout_verified-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[returncode_valid-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[returncode_valid-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[output_truncated-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[output_truncated-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_timeout-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_timeout-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[duplicate_scanner-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[duplicate_scanner-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_acquisition-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[missing_acquisition-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[standalone_good-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[standalone_good-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[standalone_missing_observation-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[standalone_missing_observation-unified]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[standalone_wrong_inventory-spanish]'),
        ('tests.test_release_acceptance_scanner_retention', 'test_actual_release_entrypoints_require_native_retention[standalone_wrong_inventory-unified]'),
    ),
    (8, 'pytest-file-results-8/0114-bfecac0bafc9.xml'): (
        ('tests.test_scanner_execution_receipt_v1', 'test_npm_receipts_cover_each_project_with_its_own_cwd_and_inputs[clean]'),
        ('tests.test_scanner_execution_receipt_v1', 'test_npm_receipts_cover_each_project_with_its_own_cwd_and_inputs[first-truncated]'),
    ),
    (0, 'pytest-file-results-0/0102-1d8714e0f421.xml'): (
        ('tests.test_report_scanner_summary_truth.TestReportScannerTruth', 'test_mixed_en'),
        ('tests.test_report_scanner_summary_truth.TestReportScannerTruth', 'test_mixed_es_mx'),
        ('tests.test_report_scanner_summary_truth.TestReportScannerTruth', 'test_unknown_and_timeout'),
        ('tests.test_report_scanner_summary_truth.TestReportScannerTruth', 'test_unbound'),
    ),
    (5, 'pytest-file-results-5/0117-ea9a1e7088ff.xml'): (
        ('tests.test_scanner_live_contracts', 'test_native_osv_valid_package_results_keep_zero_and_findings_distinct[False-0]'),
        ('tests.test_scanner_live_contracts', 'test_native_osv_valid_package_results_keep_zero_and_findings_distinct[True-1]'),
    ),
    (10, 'pytest-file-results-10/0034-be3267462405.xml'): (
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[None-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[None-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[missing-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[missing-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[corrupt-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[corrupt-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[wrong_run-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[wrong_run-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[wrong_digest-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[wrong_digest-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[failed-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[failed-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[timed_out-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[timed_out-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[missing_capture-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[missing_capture-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[source_checkout_verified-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[source_checkout_verified-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[returncode_valid-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[returncode_valid-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[output_truncated-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[output_truncated-True]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[timed_out_missing-False]'),
        ('tests.test_comprehensive_scanner_inventory_v1', 'test_existing_status_route_rechecks_bytes_before_crediting_cached_scanner[timed_out_missing-True]'),
    ),
    (4, 'pytest-file-results-4/0126-b7eb52f41401.xml'): (
        ('tests.test_source_function_conformance_v1', 'test_unknown_python_imports_reach_cycle_evaluation'),
        ('tests.test_source_function_conformance_v1', 'test_bare_web_import_cannot_clear_a_return_path'),
        ('tests.test_source_function_conformance_v1', 'test_closed_import_graph_preserves_measured_pairs'),
    ),
}
_REPLAY = "ordinary-pdf-replay-0"
_SHARDS = {f"pytest-results-{i}": i for i in range(12)}
_MAX_ARCHIVE = 32 * 1024 * 1024


def _download(opener, token, path, limit):
    # Only the GitHub request carries authorization. Never log a signed URL.
    url = _API + _PREFIX + path
    req = Request(url, headers={"Authorization": "Bearer " + token,
                               "X-GitHub-Api-Version": _REST_VERSION})
    try:
        with opener.open(req, timeout=15):
            raise ReadbackDenied("missing-archive-redirect")
    except HTTPError as error:
        with error:
            if error.code != 302 or len(error.headers.get_all("Location", [])) != 1:
                raise ReadbackDenied("archive-download-denied") from None
            link = error.headers["Location"]
    dest = urlsplit(link)
    if (dest.scheme != "https" or dest.fragment or
            (dest.netloc != "results-receiver.actions.githubusercontent.com" and
             not re.fullmatch(r"[a-z0-9]+\.blob\.core\.windows\.net", dest.netloc))):
        raise ReadbackDenied("unverified-archive-download-host")
    with opener.open(Request(link), timeout=20) as response:
        if response.status != 200 or response.geturl() != link:
            raise ReadbackDenied("unexpected-archive-response")
        data = response.read(limit + 1)
    if not data or len(data) > limit:
        raise ReadbackDenied("archive-size")
    return data


def _artifact_bytes(opener, token, row):
    data = _download(opener, token, f"/actions/artifacts/{row['id']}/zip", _MAX_ARCHIVE)
    if (len(data) != row["size_in_bytes"]
            or "sha256:" + sha256(data).hexdigest() != row["digest"]):
        raise ReadbackDenied("artifact-size-or-digest")
    return data


def _artifact_inventory(repo, p):
    page = repo(f"/actions/runs/{p.run_id}/artifacts", per_page=100)
    rows = page["artifacts"]
    if type(rows) is not list or len(rows) > 100:
        raise ReadbackDenied("artifact-page")
    _bounded_page(page, "artifacts", len(rows))
    result = {}
    ids = set()
    for row in rows:
        if type(row["id"]) is not int or row["id"] <= 0 or row["id"] in ids:
            raise ReadbackDenied("invalid-or-duplicate-artifact-id")
        ids.add(row["id"])
        name = row["name"]
        if name not in _SHARDS and name != _REPLAY:
            if name.startswith(("pytest-results-", "ordinary-pdf-replay-")):
                raise ReadbackDenied("unexpected-receipt")
            continue
        run = row["workflow_run"]
        if (name in result or row["expired"] is not False
                or type(row["size_in_bytes"]) is not int
                or not 0 < row["size_in_bytes"] <= _MAX_ARCHIVE
                or not re.fullmatch("sha256:[0-9a-f]{64}", row["digest"])
                or run["id"] != p.run_id or run["head_sha"] != p.target
                or run["head_branch"] != p.ref or run["repository_id"] != _REPO_ID
                or run["head_repository_id"] != _REPO_ID):
            raise ReadbackDenied("duplicate-stale-or-conflicting-artifact")
        result[name] = row
    if set(result) != set(_SHARDS) | {_REPLAY}:
        raise ReadbackDenied("required-artifact-missing")
    return result


# Reviewed shard, file ordinal, source, method count and pytest subtest count.
# Subtests explain suite metadata only. They never supply a required case.
_SUBTEST_FILES = {
    (11, 19): ("test_codeql_publication_boundary", 2, 3),
    (0, 102): ("test_report_scanner_summary_truth", 4, 6),
    (0, 118): ("test_self_serve_intake_binding", 10, 20),
    (4, 122): ("test_self_serve_oauth_state", 6, 4),
    (11, 120): ("test_self_serve_prefill_http", 13, 4),
    (2, 116): ("test_self_serve_requester_handoff", 21, 25),
    (4, 123): ("test_self_serve_standing", 7, 4),
    (8, 108): ("test_requester_scoped_startup", 9, 11),
    (5, 123): ("test_self_serve_commissioning", 7, 4),
    (5, 85): ("test_ordinary_cover_text_fit", 3, 2),
    (2, 115): ("test_self_serve_github_oauth_exchange", 4, 3),
    (11, 121): ("test_self_serve_runtime_mount", 12, 9),
}


def _subtest_count(archive, location, cases, pending):
    shard, filename = location
    index = int(filename.split("/")[-1][:4])
    key = shard, index
    if key not in _SUBTEST_FILES:
        return 0
    module, methods, subtests = _SUBTEST_FILES[key]
    path = f"tests/{module}.py"
    suffix = sha256(path.encode()).hexdigest()[:12]
    if (key not in pending or len(cases) != methods
            or filename != f"pytest-file-results-{shard}/{index:04d}-{suffix}.xml"):
        raise ReadbackDenied("subtest-suite-binding")
    # Read only the same digest-verified, step-bound shard archive as the XML.
    paths = archive.read(f"pytest-shard-{shard}.txt").decode().splitlines()
    log = archive.read(f"pytest-shard-{shard}.log").decode()
    marker = f"===== [{index}/{len(paths)}] {path} =====\n"
    if (paths[index - 1:index] != [path] or paths.count(path) != 1
            or log.count(marker) != 1 or log.count(f" {path} =====\n") != 1):
        raise ReadbackDenied("subtest-log-binding")
    section = log.partition(marker)[2].partition("\n===== [")[0].rstrip()
    collected = re.findall(r"^collecting \.\.\. collected (\d+) items?$", section, re.M)
    totals = list(re.finditer(
        r"^=+ (\d+) passed, (?:\d+ warnings?, )?(\d+) subtests passed in [0-9.]+s =+$",
        section, re.M))
    if (collected != [str(methods)] or len(totals) != 1 or totals[0].end() != len(section)
            or totals[0].groups() != (str(methods), str(subtests))
            or section.count("generated xml file: ") != 1
            or not re.search(r"^- generated xml file: [^\n]+/" + re.escape(filename) + r" -$", section, re.M)):
        raise ReadbackDenied("subtest-summary-conflict")
    nodes = []
    for case in cases:
        cls = case.attrib["classname"]
        if (not cls.startswith(f"tests.{module}.") or len(case)
                or (case.text or "").strip() or set(case.attrib) != {"classname", "name", "time"}):
            raise ReadbackDenied("subtest-method-not-clean")
        nodes.append(f"{path}::{cls.split('.')[-1]}::{case.attrib['name']}")
    passed = re.findall(r"^(tests/\S+) PASSED +\[ *\d+%\]$", section, re.M)
    if (len(set(nodes)) != methods or passed != nodes
            or re.search(r"\b(?:FAILED|ERROR|SKIPPED|XFAIL|XPASS|SUBFAIL)\b", section)):
        raise ReadbackDenied("subtest-method-conflict")
    pending.remove(key)
    return subtests


def _junit(data, location, expected, seen, archive, pending):
    if b"<!" in data or b"\x00" in data:
        raise ReadbackDenied("unsupported-junit")
    root = ET.fromstring(data.decode("utf-8"))
    if root.tag != "testsuites" or len(root) != 1 or root[0].tag != "testsuite":
        raise ReadbackDenied("invalid-junit-suite")
    suite = root[0]
    cases = suite.findall("testcase")
    if (not cases or suite.get("errors") != "0" or suite.get("failures") != "0"
            or len(cases) != len(list(root.iter("testcase")))
            or int(suite.attrib["tests"]) != len(cases) + _subtest_count(archive, location, cases, pending)
            or int(suite.attrib["skipped"]) != sum(c.find("skipped") is not None for c in cases)):
        raise ReadbackDenied("inconsistent-junit")
    for case in cases:
        key = case.attrib["classname"], case.attrib["name"]
        if key not in expected:
            continue
        # pytest encodes XFAIL as skipped. A required pass has no outcome
        # children, even when a suite contains unrelated allowed skips.
        if (key in seen or expected[key] != location or len(case)
                or set(case.attrib) != {"classname", "name", "time"}
                or (case.text or "").strip()):
            raise ReadbackDenied("required-case-not-unique-clean-pass")
        seen.add(key)


_UPLOAD_ACTION = "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a"
_MAX_LOG_ZIP = 128 * 1024 * 1024
_MAX_STEP = 512 * 1024


def _upload_log(logs, job, step_name, opener, token):
    # Use GitHub's attempt archive namespace, never a marker found in the
    # combined job stream. Job identity and issuer were checked by verify().
    steps = job["steps"]
    matches = [s for s in steps if s["name"] == step_name]
    if len(matches) != 1:
        raise ReadbackDenied("ambiguous-upload-step")
    step = matches[0]
    number = step["number"]
    if (type(number) is not int or number <= 0
            or sum(s["number"] == number for s in steps) != 1
            or step["status"] != "completed" or step["conclusion"] != "success"):
        raise ReadbackDenied("invalid-upload-step")
    prefix = job["name"] + "/"
    target = f"{prefix}{number}_{step_name}.txt"
    candidates = []
    for member in logs.infolist():
        if not member.filename.startswith(prefix):
            continue
        leaf = member.filename[len(prefix):]
        n, _, label = leaf.partition("_")
        if ((n.isdecimal() and int(n) == number) or label == step_name + ".txt"):
            candidates.append(member)
    # Some retained archives have only system.txt and a combined log.
    # Only GitHub's job/step-specific API can replace an absent step file.
    if not candidates and not any(m.filename.startswith(prefix) and m.filename[len(prefix):].partition("_")[0].isdecimal() for m in logs.infolist()):
        return _download(opener, token,
                         f"/actions/jobs/{job['id']}/steps/{number}/logs",
                         _MAX_STEP).decode("utf-8-sig")
    if (len(candidates) != 1 or candidates[0].filename != target
            or not 0 < candidates[0].file_size <= _MAX_STEP):
        raise ReadbackDenied("missing-or-ambiguous-upload-log")
    return logs.read(candidates[0]).decode("utf-8-sig")


def _match_upload(log, row, run_id):
    # Check both messages emitted by the pinned action and its artifact
    # library. A second group, duplicate receipt or foreign ID fails closed.
    # GitHub timestamps the first line of a multiline action input only.
    # Consume the exact remaining path lines inside the pinned action group.
    lines = []
    shard = _SHARDS.get(row["name"])
    source = iter(log.splitlines())
    paths = 0
    for line in source:
        stamp, _, message = line.partition(" ")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}\.[0-9]{1,9}Z", stamp):
            raise ReadbackDenied("unrecognized-step-log")
        if shard is not None and message.strip().startswith("path:"):
            paths += 1
            if (lines != ["##[group]Run " + _UPLOAD_ACTION, "with:", "  name: " + row["name"]]
                    or message != f"  path: pytest-file-results-{shard}/"
                    or [next(source, None) for _ in range(5)] != [
                        f"pytest-shard-{shard}.txt", f"pytest-shard-{shard}.log",
                        f"pytest-summary-{shard}.json", f"pytest-timeout-{shard}.txt", ""]):
                raise ReadbackDenied("unexpected-shard-paths")
        lines.append(message)
    if shard is not None and paths != 1:
        raise ReadbackDenied("missing-shard-paths")
    name, aid = row["name"], row["id"]
    groups = [line for line in lines if line.startswith(("##[group]", "##[endgroup]"))]
    if (groups != ["##[group]Run " + _UPLOAD_ACTION, "##[endgroup]"]
            or lines[0] != groups[0]):
        raise ReadbackDenied("unverified-action-boundary")
    end = lines.index(groups[1])
    if [line.strip() for line in lines[:end] if line.strip().startswith("name:")] != ["name: " + name]:
        raise ReadbackDenied("wrong-upload-input")
    receipts = [(i, line) for i, line in enumerate(lines)
                if any(key in line for key in ("SHA256 digest", "Artifact ID", "Artifact download URL:"))]
    if (not receipts or receipts[0][0] <= end or [line for _, line in receipts] != [
            "SHA256 digest of uploaded artifact is " + row["digest"].removeprefix("sha256:"),
            f"Artifact {name} successfully finalized. Artifact ID {aid}",
            f"Artifact {name} has been successfully uploaded! Final size is {row['size_in_bytes']} bytes. Artifact ID is {aid}",
            f"Artifact download URL: https://github.com/{_REPO}/actions/runs/{run_id}/artifacts/{aid}"]):
        raise ReadbackDenied("upload-log-metadata-conflict")


def _bind_uploads(opener, token, p, jobs, rows):
    path = f"/actions/runs/{p.run_id}/attempts/{p.attempt}/logs"
    with ZipFile(BytesIO(_download(opener, token, path, _MAX_LOG_ZIP))) as logs:
        members = logs.infolist()
        if (len(members) > 4096 or len(set(logs.namelist())) != len(members)
                or any(m.filename != m.orig_filename or "\\" in m.filename
                       or m.filename.startswith("/") or ".." in m.filename.split("/")
                       for m in members)):
            raise ReadbackDenied("ambiguous-attempt-log-archive")
        for name, row in rows.items():
            replay = name == _REPLAY
            shard = 0 if replay else _SHARDS[name]
            job, = (j for j in jobs if j["name"] == f"test-shard-{shard}")
            step = "Retain release PDF comparison" if replay else "Upload shard results"
            _match_upload(_upload_log(logs, job, step, opener, token), row, p.run_id)


def _review_receipts(repo, opener, token, p, jobs):
    rows = _artifact_inventory(repo, p)
    _bind_uploads(opener, token, p, jobs, rows)
    return _review_payloads(repo, opener, token, p, rows)


def _review_payloads(repo, opener, token, p, rows):
    # Content alone is never an upload or issuer binding.
    expected = {key: loc for loc, keys in _CASES.items() for key in keys}
    seen = set()
    pending = set(_SUBTEST_FILES)
    if len(expected) != 99:
        raise ReadbackDenied("invalid-required-case-policy")
    for name, row in rows.items():
        replay = name == _REPLAY
        shard = 0 if replay else _SHARDS[name]
        with ZipFile(BytesIO(_artifact_bytes(opener, token, row))) as archive:
            members = archive.infolist()
            if (len(members) > 2048 or len({m.filename for m in members}) != len(members)
                    or sum(m.file_size for m in members) > 128 * 1024 * 1024
                    or any(m.filename != m.orig_filename for m in members)):
                raise ReadbackDenied("ambiguous-or-oversized-archive")
            if replay:
                if archive.namelist() != ["replay.json"] or members[0].file_size > 4096:
                    raise ReadbackDenied("invalid-pdf-receipt")
                if json.loads(archive.read("replay.json"), object_pairs_hook=_unique_fields) != {
                        "status": "compared", "current_bound": "exact-match", "missing_revision": "withheld"}:
                    raise ReadbackDenied("pdf-comparison-not-exact")
                continue
            for member in members:
                if member.filename.lower().endswith(".xml"):
                    if (not re.fullmatch(rf"pytest-file-results-{shard}/[0-9]{{4}}-[0-9a-f]{{12}}\.xml",
                                         member.filename) or member.file_size > 4 * 1024 * 1024):
                        raise ReadbackDenied("unexpected-junit-member")
                    _junit(archive.read(member), (shard, member.filename), expected, seen, archive, pending)
    if pending:
        raise ReadbackDenied("subtest-suite-missing")
    if seen != set(expected):
        raise ReadbackDenied("required-case-missing")
    if rows != _artifact_inventory(repo, p):
        raise ReadbackDenied("changed-artifact-set")
    return {k: [v["id"], v["digest"]] for k, v in rows.items()}


@dataclass(frozen=True)
class PendingVerdict:
    """Evidence only. The protected issuer must separately authorize and serialize issuance."""
    admission: MergeAdmission
    context: str
    external_id: str
    qualified = False


def _binding(target, run, suite):
    return f"nico-ordinary:1282576027:1956:{target}:307341347:{run}:1:{suite}"


def _require_mirror(repo, p):
    if (p.pr != 1956 or p.merge != "57ffb308f0c8a5b9041548aeac142e4e6f972c1e"
            or p.workflow_id != 307341347 or type(p.check_suite_id) is not int
            or p.check_suite_id <= 0):
        raise ReadbackDenied("wrong-commissioning-target")
    mirror = (53179202351, 143849549247)
    if p.landed is None:
        if (p.run_id, p.check_suite_id) != mirror:
            raise ReadbackDenied("wrong-mirror-run")
    elif (p.run_id == mirror[0] or p.check_suite_id == mirror[1]
          or type(p.merge_verdict_id) is not int or p.merge_verdict_id <= 0):
        raise ReadbackDenied("reused-mirror-evidence")
    ref = "refs/heads/release/ordinary-test-merge-11"
    rows = repo("/activity", ref=ref, per_page=100)
    if len(rows) != 1:
        raise ReadbackDenied("ambiguous-mirror-activity")
    row = rows[0]
    if (row["id"] != 57959963318 or row["timestamp"] != "2027-01-01T18:16:46Z"
            or row["ref"] != ref or row["activity_type"] != "branch_creation"
            or row["before"] != "0"*40 or row["after"] != p.merge
            or row["actor"]["id"] != _OWNER_ID or row["actor"]["login"] != "BoneManTGRM"):
        raise ReadbackDenied("mirror-activity-mismatch")


def _check_slot(repo, target, context, external_id, expected_id):
    page = repo(f"/commits/{target}/check-runs", check_name=context, filter="all", per_page=100)
    count = 0 if expected_id is None else 1
    rows = _bounded_page(page, "check_runs", count)["check_runs"]
    if count:
        check = repo(f"/check-runs/{expected_id}")
        for row in (rows[0], check):
            if (row["id"] != expected_id or row["app"]["id"] != _APP_ID
                    or row["head_sha"] != target or row["name"] != context
                    or row["external_id"] != external_id or row["status"] != "completed"
                    or row["conclusion"] != "success"):
                raise ReadbackDenied("wrong-protected-check")
        return check


def read_and_verify(admission: MergeAdmission, *, app_jwt: str,
                    installation_token: str, verdict_id: int) -> EvidenceVerdict:
    """Acceptance requires the independently issued check on this exact target."""
    if type(verdict_id) is not int or verdict_id < 1:
        return EvidenceVerdict(False, ("missing-verdict-id",))
    return _snapshot(admission, app_jwt, installation_token, verdict_id)


def review_ci(admission: MergeAdmission, *, app_jwt: str, installation_token: str) -> tuple[str, ...]:
    """Pre-issuance holds only. Never return an acceptance receipt here."""
    result = prepare_verdict(admission, app_jwt=app_jwt, installation_token=installation_token)
    return ("protected-verdict-not-issued",) if isinstance(result, PendingVerdict) else result.holds


def prepare_verdict(admission: MergeAdmission, *, app_jwt: str,
                    installation_token: str) -> PendingVerdict | EvidenceVerdict:
    """Read-only. Only the protected caller supplies admission and App authentication."""
    return _snapshot(admission, app_jwt, installation_token, None)


def _snapshot(admission, app_jwt, installation_token, verdict_id):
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
            or p.attempt != 1 or not p.valid_route()
            or type(p.expires_at_epoch) is not int or time() >= p.expires_at_epoch):
        return EvidenceVerdict(False, ("invalid-reader-admission",))
    try:
        opener = build_opener(_NoRedirect())
        app = _read(opener, "/app", app_jwt)
        install = _read(opener, f"/app/installations/{_INSTALLATION_ID}", app_jwt)
        if (app["id"] != _APP_ID or app["owner"]["id"] != _OWNER_ID
                or app["permissions"] != _PERMISSIONS or install["app_id"] != _APP_ID
                or install["id"] != _INSTALLATION_ID
                or install["account"]["id"] != _OWNER_ID
                or install["account"]["login"] != "BoneManTGRM"
                or install["repository_selection"] != "selected"
                or install["suspended_at"] is not None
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

        evidence, require_exact_ref = ci_snapshot(repo, p)
        (before, after, candidate, merge, workflow, run, jobs, test_object, checks, latest_before, latest_after) = evidence
        prior = repo(f"/check-runs/{p.merge_verdict_id}") if p.landed is not None else None
        verdict = repo(f"/check-runs/{verdict_id}") if verdict_id is not None else None
        result = verify(p, pull_before=before, pull_after=after,
                      candidate=candidate, merge_commit=merge,
                      test_object=test_object, prior_check=prior,
                      workflow_bytes=workflow, run=run, jobs_page=jobs,
                      checks_page=checks, installation=install_view,
                      latest_before=latest_before, latest_after=latest_after)
        if verdict_id is not None and result.qualified and not confirmed_verdict(result, verdict, verdict_id):
            raise ReadbackDenied("missing-independent-verdict-for-target")
        if not result.qualified:
            return result
        refresh_ci(repo, opener, installation_token, p, jobs, checks, latest_after, require_exact_ref)
        # A token may be down-scoped. Check the App's repository binding too.
        bound = _read(opener, _PREFIX + "/installation", app_jwt)
        if (bound["account"]["id"] != _OWNER_ID or bound["account"]["login"] != "BoneManTGRM"
                or any(bound[key] != install[key] for key in
                       ("id", "app_id", "repository_selection", "suspended_at", "permissions"))):
            raise ReadbackDenied("installation-binding-drift")
        if p.landed is not None:
            _check_slot(repo, p.merge, result.context, _binding(p.merge, 53179202351, 143849549247),
                        p.merge_verdict_id)
        external_id = _binding(p.target, p.run_id, p.check_suite_id)
        _check_slot(repo, p.target, result.context, external_id, verdict_id)
        if time() >= p.expires_at_epoch:
            raise ReadbackDenied("review-authorization-expired")
        if verdict_id is None:
            return PendingVerdict(p, result.context, external_id)
        return result
    except ReadbackDenied as exc:
        return EvidenceVerdict(False, (str(exc),))
    except (AttributeError, KeyError, TypeError, ValueError):
        return EvidenceVerdict(False, ("malformed-github-evidence",))


def ci_snapshot(repo, p):
    """Collect authenticated CI data separately from issuer verification."""
    pr_path = f"/pulls/{p.pr}"

    def require_exact_ref():
        _require_mirror(repo, p)
        refs = {"heads/main": p.base if p.landed is None else p.target}
        if p.landed is None:
            refs.update({"heads/" + p.ref: p.merge, "heads/" + p.pr_head_ref: p.head,
                         f"pull/{p.pr}/merge": p.merge})
        for key, sha in refs.items():
            view = repo("/git/ref/" + key)
            if (view["ref"] != "refs/" + key or view["object"]["type"] != "commit"
                    or view["object"]["sha"] != sha):
                raise ReadbackDenied("verification-ref-drift")
        page = _bounded_page(repo(f"/actions/workflows/{p.workflow_id}/runs",
                                  branch=p.ref, event="push", head_sha=p.target,
                                  per_page=100), "workflow_runs", 1)
        if page["workflow_runs"][0]["id"] != p.run_id:
            raise ReadbackDenied("superseded-run")

    require_exact_ref()
    before = repo(pr_path)
    for revision, expected_tree, parent in (
        ("56a9fc15c678cbc9be194ed354c8c89edb4ae9b3", "5a1b3334d3091838191955f6a43f6099820bf7a3", "123547a9a87e838b35f3a0dd1bed3e6de70b3a2e"),
        ("123547a9a87e838b35f3a0dd1bed3e6de70b3a2e", "c39e95c8827ab82a7811a7050806c215d2096a5c", "4e9a1798e09538bc985e3da545c59231b850a4d6"),
        ("4e9a1798e09538bc985e3da545c59231b850a4d6", "ce3ab8de37d82d73a3e5bbe679df84c3ca297b08", "dcee4adf5112bc870925c49679936b0cc851b304"),
        ("dcee4adf5112bc870925c49679936b0cc851b304", "ab1e9af4116b31d74f3287edda6ca8e6366e67ce", "a69d94bee3500b698a4b4ec973e6495f4fc7a06e"),
        ("a69d94bee3500b698a4b4ec973e6495f4fc7a06e", "af690e08bfb5804b6c29a4e76ed04486c804e6e1", p.base),
    ):
        payload = repo("/git/commits/" + revision)
        if (payload["sha"] != revision or payload["tree"]["sha"] != expected_tree
                or [r["sha"] for r in payload["parents"]] != [parent]):
            raise ReadbackDenied("wrong-product-lineage")
    candidate = repo(f"/git/commits/{p.head}")
    if candidate["sha"] != p.head or candidate["tree"]["sha"] != p.tree:
        raise ReadbackDenied("candidate-tree-drift")
    merge = repo(f"/git/commits/{p.target}")
    test_object = repo(f"/git/commits/{p.merge}") if p.landed is not None else None
    path = quote(p.workflow_path, safe="/")
    workflow = _workflow_blob(repo("/contents/" + path, ref=p.target), p.workflow_path)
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
    return (before, after, candidate, merge, workflow, run, jobs, test_object, checks, latest_before, latest_after), require_exact_ref


def refresh_ci(repo, opener, installation_token, p, jobs, checks, latest_after, require_exact_ref):
    latest_path = f"/actions/runs/{p.run_id}"
    run_path = latest_path + f"/attempts/{p.attempt}"
    try:
        receipts = _review_receipts(repo, opener, installation_token, p, jobs["jobs"])
        require_exact_ref()
        if (repo(latest_path) != latest_after or time() >= p.expires_at_epoch
                or repo(run_path + "/jobs", per_page=100) != jobs
                or repo(f"/check-suites/{p.check_suite_id}/check-runs",
                        filter="all", per_page=100) != checks):
            raise ReadbackDenied("stale-receipt-snapshot")
    except ReadbackDenied:
        raise
    except Exception:
        # Do not surface redirect URLs, archive data or XML parse details.
        raise ReadbackDenied("receipt-unreadable-or-malformed") from None
    return receipts
