"""Offline intake checks using browser doubles and an in-process SQLite backend."""
import ast
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/spanish_comprehensive_live_acceptance_v3.py"
from scripts.nico_production_ci_fixture import fixture_identity
from tests.test_pinned_production_fixture_intake import spanish

FIXTURE = fixture_identity()[:2]
REPOSITORY = FIXTURE[0].removeprefix("https://github.com/")
PROOF_CUSTOMER = "nico_production_proof"
PROOF_PROJECT = "spanish_comprehensive_production"
RUN_ID = "comprun_" + "a" * 32
ORIGIN = "https://fixture.invalid"


@pytest.fixture
def submit(spanish):
    return spanish._submit_and_verify_spanish_intake


class Response:
    url = ORIGIN + "/api/nico/assessment/comprehensive-intake"
    def __init__(self, status=200, payload=None, posted=None):
        self.request = SimpleNamespace(method="POST", post_data=json.dumps(posted))
        self.status = status
        self.ok = 200 <= status < 300
        self.payload = {"run_id": RUN_ID, "operation": "intake_started"} if payload is None else payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class Page:
    def __init__(self, response, *, early=(), late=()):
        self.response = response
        self.events = []
        self.early = early
        self.late = iter(late)
        self.listeners = []
        self.waits = 0

    def on(self, event, callback):
        assert event == "response"
        self.listeners.append(callback)

    def remove_listener(self, event, callback):
        assert event == "response"
        self.listeners.remove(callback)

    def emit(self, response):
        for callback in self.listeners:
            callback(response)

    def wait_for_event(self, event, *, predicate, timeout):
        assert event == "response" and 0 < timeout <= 180_000
        self.waits += 1
        for response in self.late:
            self.emit(response)
            if predicate(response):
                return response
        raise TimeoutError("synthetic browser recovery timeout")

    def expect_response(self, predicate, *, timeout):
        self.events.append("watch")
        assert timeout == 180_000
        self.matches_intake = predicate
        for url, method in [(self.response.url, "GET"),
                            (ORIGIN + "/api/nico/assessment/comprehensive-run/" + RUN_ID, "POST"),
                            ("https://unrelated.invalid/api/nico/assessment/comprehensive-intake", "POST")]:
            assert not predicate(SimpleNamespace(url=url, request=SimpleNamespace(method=method)))
        page = self
        class Pending:
            value = page.response
            def __enter__(self):
                return self
            def __exit__(self, *args):
                page.events.append("received")
        return Pending()

    def locator(self, selector):
        assert selector == '[data-assessment-primary-action="true"]'
        return self

    def click(self):
        self.events.append("click")
        assert self.events.count("click") == 1
        assert self.matches_intake(self.response)
        self.emit(self.response)
        for response in self.early:
            self.emit(response)


def test_accepted_response_is_observed_before_returning_exact_identity(submit):
    page = Page(Response())
    assert submit(page, frontend_origin=ORIGIN) == RUN_ID
    assert page.events == ["watch", "click", "received"]


@pytest.mark.parametrize('operation', ['intake_pending', 'intake_failed', None, 'PRIVATE', 'intake_started', 'intake_idempotent_reuse'])
def test_reservation_id_never_counts_as_backend_acceptance(submit, operation):
    with pytest.raises(AssertionError, match='does not establish backend acceptance') as caught:
        submit(Page(Response(payload={'run_id': RUN_ID, 'operation': operation,
                                        'intake_reserved': True, 'message': 'PRIVATE'})),
                 frontend_origin=ORIGIN)
    assert 'PRIVATE' not in str(caught.value)


def test_exact_idempotent_reuse_is_accepted(submit):
    assert submit(Page(Response(payload={'run_id': RUN_ID,
                    'operation': 'intake_idempotent_reuse'})), frontend_origin=ORIGIN) == RUN_ID


@pytest.mark.parametrize("status,body,code", [
    (422, {"detail": {"code": "spanish_report_generation_unavailable", "message": "PRIVATE"}}, "spanish_report_generation_unavailable"),
    (422, {"detail": {"code": "unsupported_report_language", "message": "PRIVATE"}}, "unsupported_report_language"),
    (403, {"detail": {"code": "PRIVATE"}}, "unclassified_intake_rejection"),
    (500, ValueError("PRIVATE"), "unclassified_intake_rejection"),
    (404, ["PRIVATE"], "unclassified_intake_rejection"),
])
def test_rejection_fails_with_status_and_allowlisted_code_only(submit, status, body, code):
    with pytest.raises(AssertionError) as caught:
        submit(Page(Response(status, body)), frontend_origin=ORIGIN)
    assert f"HTTP {status}" in str(caught.value)
    assert code in str(caught.value)
    assert "PRIVATE" not in str(caught.value)


@pytest.mark.parametrize("payload", [{"operation": "intake_started"}, {"operation": "intake_started", "run_id": "PRIVATE"}])
def test_success_without_valid_backend_identity_is_not_accepted(submit, payload):
    with pytest.raises(AssertionError, match="accepted intake response lacks a valid run identity") as caught:
        submit(Page(Response(200, payload)), frontend_origin=ORIGIN)
    assert "PRIVATE" not in str(caught.value)


@pytest.mark.parametrize('payload', [[], ValueError('PRIVATE')])
def test_malformed_success_body_does_not_establish_acceptance(submit, payload):
    with pytest.raises(AssertionError, match='does not establish backend acceptance') as caught:
        submit(Page(Response(200, payload)), frontend_origin=ORIGIN)
    assert 'PRIVATE' not in str(caught.value)


def test_transport_timeout_propagates_without_retry(submit):
    class TimeoutPage(Page):
        def expect_response(self, *args, **kwargs):
            self.events.append("watch")
            raise TimeoutError("response timeout")
    page = TimeoutPage(Response())
    with pytest.raises(TimeoutError):
        submit(page, frontend_origin=ORIGIN)
    assert page.events == ["watch"]


def test_proof_requires_accepted_identity_before_existing_durable_checks():
    source = SOURCE.read_text()
    run = source[source.index("def _commercial_spanish_run_proof("):source.index("def install_spanish_terminal_boundary(")]
    assert run.index("_submit_and_verify_spanish_intake(") < run.index("_wait_for_run_id(")
    assert run.index("assert browser_run_id == run_id") < run.index("_fetch_and_verify_durable_engagement(")
    assert "assert base.recovery._start_count(requests) == 1" in run


@pytest.mark.parametrize("outcome", ["timeout", "mismatch", "reservation_timeout", "foreign_confirmation"])
def test_ui_failure_retains_and_cleans_up_only_the_backend_accepted_id(submit, outcome):
    # Execute the actual acceptance block and existing finally block in isolation.
    # All other UI/render work is outside this failure boundary.
    tree = ast.parse(SOURCE.read_text())
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == "_commercial_spanish_run_proof")
    boundary = next(n for n in function.body if isinstance(n, ast.Try))
    start = next(i for i, n in enumerate(boundary.body)
                 if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                 and isinstance(n.value.func, ast.Name)
                 and n.value.func.id == "_submit_and_verify_spanish_intake")
    stop = next(i for i in range(start, len(boundary.body))
                if isinstance(boundary.body[i], ast.Assert)
                and "browser_run_id" in ast.unparse(boundary.body[i].test))
    isolated = ast.Module(body=[ast.Try(body=boundary.body[start:stop+1],
                                       handlers=[], orelse=[], finalbody=boundary.finalbody)],
                          type_ignores=[])
    events = []
    args = SimpleNamespace()
    def wait(*unused):
        if outcome == "timeout":
            raise TimeoutError("UI persistence timeout")
        return "comprun_" + "b" * 32, {}
    def cancel(page, origin, run_id):
        events.append(("cancel", run_id))
        return {"succeeded": True}
    namespace = {"page": object(), "origin": ORIGIN, "args": args, "fixture": None,
                 "run_id": "", "proof_completed": False,
                 "_submit_and_verify_spanish_intake": lambda *a, **k: RUN_ID,
                 "context": SimpleNamespace(close=lambda: events.append(("close",))),
                 "base": SimpleNamespace(_cancel_proof_run=cancel,
                                         recovery=SimpleNamespace(_wait_for_run_id=wait))}
    if outcome in {"reservation_timeout", "foreign_confirmation"}:
        reads = [_read(_status(run_id="comprun_" + "b" * 32))] if outcome == "foreign_confirmation" else []
        namespace.update(page=_pending_page(early=reads), fixture=FIXTURE,
                         _submit_and_verify_spanish_intake=submit)
    expected = TimeoutError if outcome in {"timeout", "reservation_timeout"} else AssertionError
    with pytest.raises(expected):
        exec(compile(ast.fix_missing_locations(isolated), str(SOURCE), "exec"), namespace)
    if outcome in {"reservation_timeout", "foreign_confirmation"}:
        assert events == [("close",)]
        assert not getattr(args, "proof_run_id", "") and not hasattr(args, "proof_cleanup")
        assert not namespace["page"].listeners
        return
    assert args.proof_run_id == RUN_ID
    assert args.proof_cleanup == {"succeeded": True}
    assert events == [("cancel", RUN_ID), ("close",)]


def _github_request():
    return {
        "run_id": RUN_ID, "repository": REPOSITORY, "provider": "github",
        "expected_commit_sha": FIXTURE[1], "authorized": True,
        "authorization_confirmed": True, "report_language": "es-MX",
        "customer_id": PROOF_CUSTOMER, "project_id": PROOF_PROJECT,
    }


def _github_receipt():
    return {
        "operation": "started", "run_id": RUN_ID, "repository": REPOSITORY,
        "commit_sha": FIXTURE[1], "explicit_commit_sha_bound": FIXTURE[1],
        "repository_snapshot_verification": "required_next_stage",
        "repository_processing_begun": False, "repository_provider": "github",
        "provider_access_mode": "anonymous_public", "provider_credential_used": False,
        "customer_id": PROOF_CUSTOMER, "project_id": PROOF_PROJECT,
        "report_language": "es-MX", "human_review_required": True, "client_delivery_allowed": False,
    }


@pytest.mark.parametrize(("request_change", "receipt_change"), [
    ({"run_id": "comprun_" + "b" * 32}, {}), ({"repository": "unowned/other"}, {}),
    ({"provider": "gitlab"}, {}), ({"expected_commit_sha": "e" * 40}, {}),
    ({"authorized": False}, {}), ({"authorization_confirmed": False}, {}),
    ({}, {"operation": "intake_idempotent_reuse", "repository_snapshot_verification": "already_verified"}),
    ({}, {"operation": "intake_pending"}), ({}, {"operation": "intake_failed"}),
    ({}, {"intake_reserved": True}), ({}, {"commit_sha": "e" * 40}),
    ({}, {"explicit_commit_sha_bound": None}), ({}, {"repository": "unowned/other"}),
    ({}, {"repository_snapshot_verification": "already_verified"}),
    ({}, {"repository_processing_begun": True}), ({}, {"provider_credential_used": True}),
    ({}, {"provider_access_mode": "authenticated_read_only"}), ({}, {"repository_provider": None}),
    ({}, {"customer_id": "wrong-scope"}), ({}, {"project_id": "wrong-scope"}),
    ({}, {"client_delivery_allowed": True}), ({}, {"human_review_required": False}),
])
def test_invalid_github_receipt_or_request_never_establishes_acceptance(submit, request_change, receipt_change):
    response = Response(payload={**_github_receipt(), **receipt_change},
                        posted={**_github_request(), **request_change})
    with pytest.raises(AssertionError):
        submit(Page(response), frontend_origin=ORIGIN, fixture=FIXTURE)


def test_generic_started_receipt_is_rejected_without_the_reviewed_fixture(submit):
    with pytest.raises(AssertionError, match="does not establish backend acceptance"):
        submit(Page(Response(payload=_github_receipt())), frontend_origin=ORIGIN)


def test_real_github_explicit_commit_receipt_qualifies_only_the_durable_start(submit, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from nico import comprehensive_api_routes as routes
    from tests.test_comprehensive_api_routes import _controller

    def unexpected_source_acquisition(*args, **kwargs):
        pytest.fail("A durable start must not acquire the source")

    monkeypatch.setattr(routes, "capture_repository_snapshot", unexpected_source_acquisition)
    app = FastAPI()
    controller = _controller(tmp_path / "fixture.sqlite")
    routes.register_comprehensive_api_routes(app, controller=controller)
    client = TestClient(app)
    request = _github_request()
    # Hold the first synthetic lease while the same submitted ID observes its pending projection.
    started, release = Event(), Event()
    start_run = controller.start

    def hold_lease(payload):
        started.set()
        assert release.wait(10)
        return start_run(payload)

    monkeypatch.setattr(controller, "start", hold_lease)
    route = "/assessment/comprehensive-intake"
    with ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(client.post, route, json=request)
        try:
            assert started.wait(10)
            reserved = TestClient(app).post(route, json=request)
        finally:
            release.set()
        receipt = first.result(timeout=10)
    assert reserved.status_code == 200 and reserved.json()["operation"] == "intake_pending"
    assert receipt.status_code == 200
    assert receipt.json()["operation"] == "started"
    assert receipt.json()["repository_processing_begun"] is False
    run_id = submit(Page(Response(payload=receipt.json(), posted=request)),
                      frontend_origin=ORIGIN, fixture=FIXTURE)
    assert run_id == RUN_ID
    assert controller._service.load_public_intake(run_id)["status"] == "accepted"
    status = client.get(f"/assessment/comprehensive-run/{run_id}",
                        headers={"X-NICO-Browser-Projection": "terminal-manifest-v1"})
    assert status.status_code == 200
    body = status.json()
    assert body["run_id"] == run_id and body["commit_sha"] == FIXTURE[1]
    assert body["repository"] == REPOSITORY
    assert body["record"]["identity"]["repository"] == REPOSITORY
    assert body["record"]["identity"]["run_id"] == run_id
    assert "immutable_repository_snapshot" not in body["completed_stages"]
    reserved_page = Page(Response(payload=reserved.json(), posted=request), early=[_read(body)])
    assert submit(reserved_page, frontend_origin=ORIGIN, fixture=FIXTURE) == run_id
    assert reserved_page.events.count("click") == 1 and not reserved_page.listeners


def test_malformed_pinned_request_is_redacted(submit):
    response = Response(payload=_github_receipt())
    response.request.post_data = "PRIVATE INVALID JSON"
    with pytest.raises(AssertionError) as caught:
        submit(Page(response), frontend_origin=ORIGIN, fixture=FIXTURE)
    assert "PRIVATE" not in str(caught.value)


def test_pinned_terminal_proof_rejects_a_durable_pin_without_snapshot_evidence(spanish):
    status_body = {**_github_receipt(), "terminal": True, "status": "review_required"}
    response = SimpleNamespace(ok=True, status=200, headers={},
                               body=lambda: json.dumps(status_body).encode(),
                               json=lambda: status_body)
    page = SimpleNamespace(request=SimpleNamespace(get=lambda *args, **kwargs: response))
    with pytest.raises(AssertionError, match="Immutable source snapshot was never attached"):
        spanish._verify_localized_spanish_terminal_artifacts.__wrapped__(
            page, frontend_origin=ORIGIN, run_id=RUN_ID, expected_commit_sha=FIXTURE[1], fixture=FIXTURE,
        )


def _pending(**changes):
    return {
        "artifact_schema": "nico.comprehensive_public_intake_reservation.v1",
        "service_id": "comprehensive", "operation": "intake_pending",
        "intake_reserved": True, "terminal": False, "status": "running",
        "canonical_status": "intake_pending", "current_stage": "provider_source_acquisition",
        "repository_provider": "github", "provider_access_mode": "pending",
        "provider_credential_used": False, "failure_code": "", "retryable": True,
        "run_id": RUN_ID, "repository": REPOSITORY, "customer_id": PROOF_CUSTOMER,
        "project_id": PROOF_PROJECT, "report_language": "es-MX", "assessment_depth": "core",
        "human_review_required": True, "client_delivery_allowed": False, **changes,
    }


def _status(**changes):
    identity = {
        "run_id": RUN_ID, "repository": REPOSITORY, "commit_sha": FIXTURE[1],
        "customer_id": PROOF_CUSTOMER, "project_id": PROOF_PROJECT, "report_language": "es-MX",
    }
    return {
        **identity, "artifact_schema": "nico.comprehensive_api_controller.v8", "service_id": "comprehensive",
        "operation": "status", "record": {"identity": identity.copy()}, "repository_provider": "github",
        "human_review_required": True, "client_delivery_allowed": False, **changes,
    }


STATUS_URL = ORIGIN + "/api/nico/assessment/comprehensive-run/" + RUN_ID


def _read(payload, *, url=STATUS_URL, status=200, method="GET"):
    response = Response(status, payload)
    response.url = url
    response.request.method = method
    return response


def _pending_page(*, early=(), late=()):
    return Page(Response(payload=_pending(), posted=_github_request()), early=early, late=late)


@pytest.mark.parametrize("early", [True, False], ids=["immediate", "delayed"])
def test_pending_waits_for_the_browsers_same_run_confirmation(submit, early):
    events = [
        _read({}, url=STATUS_URL.replace("fixture.invalid", "other.invalid")),
        _read({}, url=STATUS_URL.replace(RUN_ID, "comprun_" + "b" * 32)),
        _read({}, method="POST", url=STATUS_URL + "/continue"),
        _read({}, status=404), _read({"detail": {"retryable": True}}, status=503),
        _read(_pending()), _read(_status()),
    ]
    page = _pending_page(early=events if early else (), late=() if early else events)
    assert submit(page, frontend_origin=ORIGIN, fixture=FIXTURE) == RUN_ID
    assert page.events == ["watch", "click", "received"] and not page.listeners
    assert (page.waits == 0) == early


@pytest.mark.parametrize("change", [
    {"artifact_schema": "PRIVATE"}, {"operation": "intake_failed"}, {"terminal": True},
    {"intake_reserved": False}, {"status": "failed"}, {"canonical_status": "intake_failed"},
    {"run_id": "comprun_" + "b" * 32}, {"repository": "unowned/other"},
    {"project_id": "PRIVATE"}, {"report_language": "en"},
])
def test_invalid_reservation_never_observes_recovery(submit, change):
    page = Page(Response(payload=_pending(**change), posted=_github_request()), late=[_read(_status())])
    with pytest.raises(AssertionError) as caught:
        submit(page, frontend_origin=ORIGIN, fixture=FIXTURE)
    assert page.waits == 0 and not page.listeners and "PRIVATE" not in str(caught.value)


@pytest.mark.parametrize("body", [
    _status(run_id="comprun_" + "b" * 32), _status(repository="unowned/PRIVATE"),
    _status(commit_sha="0" * 40), _status(customer_id="wrong"), _status(project_id="wrong"),
    _status(report_language="en"), _status(human_review_required=False),
    _status(client_delivery_allowed=True), _status(artifact_schema="PRIVATE"), _status(record={}),
    _status(record={"identity": {**_status()["record"]["identity"], "run_id": "comprun_" + "b" * 32}}),
    _status(record={"identity": {**_status()["record"]["identity"], "commit_sha": "e" * 40}}),
    _status(record={"identity": {**_status()["record"]["identity"], "repository": "other/PRIVATE"}}),
    _status(operation="PRIVATE"), _pending(terminal=True, operation="intake_failed", failure_code="PRIVATE"),
    ValueError("PRIVATE"),
])
def test_recovery_cannot_accept_a_different_or_unconfirmed_run(submit, body):
    page = _pending_page(early=[_read(body)])
    with pytest.raises(AssertionError) as caught:
        submit(page, frontend_origin=ORIGIN, fixture=FIXTURE)
    assert "PRIVATE" not in str(caught.value) and not page.listeners


def test_recovery_rejection_redacts_backend_text(submit):
    page = _pending_page(early=[_read({"detail": {"code": "PRIVATE", "message": "PRIVATE"}}, status=403)])
    with pytest.raises(AssertionError) as caught:
        submit(page, frontend_origin=ORIGIN, fixture=FIXTURE)
    assert "403" in str(caught.value) and "PRIVATE" not in str(caught.value)
    assert not page.listeners
