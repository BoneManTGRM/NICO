"""Only typed, same-revision evidence gaps reach an authenticated requester's progress."""
from dataclasses import replace
import json
from types import SimpleNamespace

import httpx
import pytest

from nico.self_serve_candidate.download_binding import DownloadUnavailable
from nico.self_serve_candidate.provider_download import VerifiedSession
from nico.self_serve_candidate.requester_reports import RequesterReports, _native_delivery_notice, _native_gap
from tests import test_self_serve_report_issuance as fixtures
from tests.test_self_serve_requester_handoff import OWNER, SyntheticGitHub
from tests.test_native_automated_issuance import _digest, _native_row
from tests.test_native_build_reporting import IDENTITY


@pytest.mark.parametrize("native", [False, True])
def test_terminal_progress_explains_only_the_owned_native_pair_without_grants(tmp_path, monkeypatch, native):
    package = fixtures._package
    if native:
        def with_owned_source(language):
            value = package(language)
            value["json"]["repository_evidence"] = {"inventory_paths": ["CMakeLists.txt", "src/owned.c"]}
            return value
        monkeypatch.setattr(fixtures, "_package", with_owned_source)
    app, store, record, _, _, _, principal = fixtures.issuer_fixture(tmp_path, monkeypatch, automatic=True)
    run = store.bound_run(record["identity"]["run_id"], principal)
    github = SyntheticGitHub()
    reports = RequesterReports(store, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(github)))
    session = VerifiedSession(OWNER, github.tokens[OWNER])
    request = SimpleNamespace(app=app)
    response = reports.read(request, run_id=run.run_id, locale=None, action="progress", session=session)
    payload = json.loads(response.body)
    assert "private" in response.headers["Cache-Control"]
    assert payload["available_locales"] == [] and payload["status"] == "completed"
    if native:
        assert payload["delivery_notice"] == "native_build_unverified"
    else:
        assert payload["delivery_notice"] == "analyzer_evidence_unverified"
    assert store.available_locales(run) == []
    github.revoked.add(OWNER)
    with pytest.raises(DownloadUnavailable):
        reports.read(request, run_id=run.run_id, locale=None, action="progress", session=session)
    with pytest.raises(ValueError, match="requester_progress_changed"):
        _native_delivery_notice(app.state.comprehensive_api_controller._service, replace(run, revision=0), {})


@pytest.mark.parametrize(("missing", "expected"), [
    ({"address", "undefined"}, "native_replays_unverified"), ({"address"}, "native_asan_replay_unverified"),
    ({"undefined"}, "native_ubsan_replay_unverified"), (set(), "native_checks_unverified"),
])
def test_progress_names_only_unverified_replays_on_the_same_owned_build(missing, expected):
    row = _native_row(IDENTITY)
    build = row["cpp_build_evidence"]
    scope = build["runtime_scope"]
    for result in scope["sanitizers"]:
        if result["kind"] in missing:
            result.update(binary_replay=None, binary_instrumentation_verified=False)
    build["runtime_summary_sha256"] = _digest(scope)
    canonical = {"identity": {**IDENTITY, "scan_id": row["scan_id"]}, "scanner_execution_records": [row]}
    assert _native_gap(canonical, IDENTITY) == expected
    assert _native_gap(canonical, {**IDENTITY, "run_id": "other"}) == "native_checks_unverified"


def test_retained_baseline_failure_reaches_progress_even_if_later_static_analysis_did_not_run():
    row = _native_row(IDENTITY)
    row["execution_observed_for_this_report"] = False
    baseline = row["cpp_build_evidence"]["baseline_native_evidence"]
    baseline.update(native_exit_code=8, tests_passed=False, failed=["unit"], passed=["integration"])
    canonical = {"identity": {**IDENTITY, "scan_id": row["scan_id"]}, "scanner_execution_records": [row]}
    assert _native_gap(canonical, IDENTITY) == "native_baseline_failed"
