"""Offline intake checks using browser doubles and an in-process SQLite backend."""
import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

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


def helper():
    tree = ast.parse(SOURCE.read_text())
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == "_submit_and_verify_spanish_intake"]
    assert len(selected) == 1, "proof must verify actual intake response before metadata polling"
    namespace = {"Any": Any, "json": json,
                 "base": SimpleNamespace(recovery=SimpleNamespace(ACTION_SELECTOR="button.submit"),
                                         PROOF_CUSTOMER_ID=PROOF_CUSTOMER, PROOF_PROJECT_ID=PROOF_PROJECT)}
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace["_submit_and_verify_spanish_intake"]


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
    def __init__(self, response):
        self.response = response
        self.events = []

    def expect_response(self, predicate, *, timeout):
        self.events.append("watch")
        assert timeout == 180_000
        assert predicate(self.response)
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
        assert selector == "button.submit"
        return self

    def click(self):
        self.events.append("click")


def test_accepted_response_is_observed_before_returning_exact_identity():
    page = Page(Response())
    assert helper()(page, frontend_origin=ORIGIN) == RUN_ID
    assert page.events == ["watch", "click", "received"]


@pytest.mark.parametrize('operation', ['intake_pending', 'intake_failed', None, 'PRIVATE', 'intake_started', 'intake_idempotent_reuse'])
def test_reservation_id_never_counts_as_backend_acceptance(operation):
    with pytest.raises(AssertionError, match='does not establish backend acceptance') as caught:
        helper()(Page(Response(payload={'run_id': RUN_ID, 'operation': operation,
                                        'intake_reserved': True, 'message': 'PRIVATE'})),
                 frontend_origin=ORIGIN)
    assert 'PRIVATE' not in str(caught.value)


def test_exact_idempotent_reuse_is_accepted():
    assert helper()(Page(Response(payload={'run_id': RUN_ID,
                    'operation': 'intake_idempotent_reuse'})), frontend_origin=ORIGIN) == RUN_ID


@pytest.mark.parametrize("status,body,code", [
    (422, {"detail": {"code": "spanish_report_generation_unavailable", "message": "PRIVATE"}}, "spanish_report_generation_unavailable"),
    (422, {"detail": {"code": "unsupported_report_language", "message": "PRIVATE"}}, "unsupported_report_language"),
    (403, {"detail": {"code": "PRIVATE"}}, "unclassified_intake_rejection"),
    (500, ValueError("PRIVATE"), "unclassified_intake_rejection"),
    (404, ["PRIVATE"], "unclassified_intake_rejection"),
])
def test_rejection_fails_with_status_and_allowlisted_code_only(status, body, code):
    with pytest.raises(AssertionError) as caught:
        helper()(Page(Response(status, body)), frontend_origin=ORIGIN)
    assert f"HTTP {status}" in str(caught.value)
    assert code in str(caught.value)
    assert "PRIVATE" not in str(caught.value)


@pytest.mark.parametrize("payload", [{"operation": "intake_started"}, {"operation": "intake_started", "run_id": "PRIVATE"}])
def test_success_without_valid_backend_identity_is_not_accepted(payload):
    with pytest.raises(AssertionError, match="accepted intake response lacks a valid run identity") as caught:
        helper()(Page(Response(200, payload)), frontend_origin=ORIGIN)
    assert "PRIVATE" not in str(caught.value)


@pytest.mark.parametrize('payload', [[], ValueError('PRIVATE')])
def test_malformed_success_body_does_not_establish_acceptance(payload):
    with pytest.raises(AssertionError, match='does not establish backend acceptance') as caught:
        helper()(Page(Response(200, payload)), frontend_origin=ORIGIN)
    assert 'PRIVATE' not in str(caught.value)


def test_transport_timeout_propagates_without_retry():
    class TimeoutPage(Page):
        def expect_response(self, *args, **kwargs):
            self.events.append("watch")
            raise TimeoutError("response timeout")
    page = TimeoutPage(Response())
    with pytest.raises(TimeoutError):
        helper()(page, frontend_origin=ORIGIN)
    assert page.events == ["watch"]


def test_proof_requires_accepted_identity_before_existing_durable_checks():
    source = SOURCE.read_text()
    run = source[source.index("def _commercial_spanish_run_proof("):source.index("def install_spanish_terminal_boundary(")]
    assert run.index("_submit_and_verify_spanish_intake(") < run.index("_wait_for_run_id(")
    assert run.index("assert browser_run_id == run_id") < run.index("_fetch_and_verify_durable_engagement(")
    assert "assert base.recovery._start_count(requests) == 1" in run


@pytest.mark.parametrize("outcome", ["timeout", "mismatch"])
def test_ui_failure_retains_and_cleans_up_only_the_backend_accepted_id(outcome):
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
    expected = TimeoutError if outcome == "timeout" else AssertionError
    with pytest.raises(expected):
        exec(compile(ast.fix_missing_locations(isolated), str(SOURCE), "exec"), namespace)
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
def test_invalid_github_receipt_or_request_never_establishes_acceptance(request_change, receipt_change):
    response = Response(payload={**_github_receipt(), **receipt_change},
                        posted={**_github_request(), **request_change})
    with pytest.raises(AssertionError):
        helper()(Page(response), frontend_origin=ORIGIN, fixture=FIXTURE)


def test_generic_started_receipt_is_rejected_without_the_reviewed_fixture():
    with pytest.raises(AssertionError, match="does not establish backend acceptance"):
        helper()(Page(Response(payload=_github_receipt())), frontend_origin=ORIGIN)


def test_real_github_explicit_commit_receipt_qualifies_only_the_durable_start(tmp_path, monkeypatch):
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
    receipt = client.post("/assessment/comprehensive-intake", json=request)
    assert receipt.status_code == 200
    assert receipt.json()["operation"] == "started"
    assert receipt.json()["repository_processing_begun"] is False
    run_id = helper()(Page(Response(payload=receipt.json(), posted=request)),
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


def test_malformed_pinned_request_is_redacted():
    response = Response(payload=_github_receipt())
    response.request.post_data = "PRIVATE INVALID JSON"
    with pytest.raises(AssertionError) as caught:
        helper()(Page(response), frontend_origin=ORIGIN, fixture=FIXTURE)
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
