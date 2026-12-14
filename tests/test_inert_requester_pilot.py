"""The hosted pilot can construct workflow fixtures only, independently of the scanner pipeline."""
from io import BytesIO
import json
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from pypdf import PdfReader

from nico import comprehensive_api_routes as ordinary
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_review_decision_v1 import report_package_from_record, review_artifact_identity
from nico.comprehensive_run_record import create_comprehensive_run_record
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate.issuer_policy import current_native_policy
from nico.self_serve_candidate.pilot_receipt import DISCLOSURES, MARKER
from nico.self_serve_candidate.report_issuance import _sealed_pair
from scripts.requester_pilot import InertPilotController, _IsolatedPilotDatabase, _PrivatePilotRoutes, create_app


@pytest.mark.parametrize("language", ["en", "es-MX"])
def test_inert_job_rechecks_scope_and_retains_unassessed_fixture(tmp_path, monkeypatch, language):
    def forbidden(*args, **kwargs):
        pytest.fail("A repository acquisition or ordinary assessment was attempted")

    monkeypatch.setattr(ordinary, "capture_repository_snapshot", forbidden)
    monkeypatch.setattr(ComprehensiveApiController, "continue_run", forbidden)
    policy = {"policy": "ordinary-zero-review-en-es-MX-v1", "recipient_actor_id": 12, "app_id": 56,
              "installation_id": 34, "repository_id": 78, "commit_sha": "a" * 40}
    policy_file = tmp_path / "policy.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))

    def connect():
        return sqlite3.connect(tmp_path / "pilot.sqlite")

    store = ComprehensiveRunStore(connect, dialect="sqlite")
    store.ensure_schema()
    controller = InertPilotController(store, current_native_policy())
    run_id = "comprun_5251" + "a" * 28
    identity = {"run_id": run_id, "repository": "Fixture/NICO", "customer_id": "github-user-12",
                "project_id": "github-repository-78", "commit_sha": policy["commit_sha"]}
    record = create_comprehensive_run_record(**identity, authorized=True, evidence_ledger_id="fixture",
                                             report_language=language)
    store.create(record)
    reservation = {**identity, "provider": "github",
                   "requester_binding": {"pilot": True, "actor_id": 12, "app_id": 56, "installation_id": 34,
                                         "repository_id": 78, "source_commit": identity["commit_sha"],
                                         "request_sha256": "sha256:" + "b" * 64}}
    service = controller._service
    with pytest.raises(RuntimeError, match='live_assessment_unavailable'):
        service.resume(run_id)
    lease = service.reserve_public_intake(run_id=run_id, request_sha256=ordinary._public_intake_request_sha256(reservation),
                                          payload=reservation)
    assert service.complete_public_intake(run_id=run_id, lease_id=lease["lease_id"], commit_sha=identity["commit_sha"])

    policy_file.write_text(json.dumps(policy | {"installation_id": 321}))
    with pytest.raises(ValueError, match="pilot_binding_changed"):
        controller.continue_run(run_id, {})
    assert store.load(run_id)["revision"] == record["revision"]
    policy_file.write_text(json.dumps(policy))
    controller.continue_run(run_id, {})
    terminal = store.load(run_id)
    assert terminal["status"] == "review_required" and terminal["terminal"]
    assert all(step[MARKER] is True for step in terminal["stage_results"].values())
    assert report_package_from_record(terminal)["json"]["scanner_execution_records"] == []
    assert terminal["client_delivery_allowed"] is False
    controller.continue_run(run_id, {})
    assert store.load(run_id)["integrity_sha256"] == terminal["integrity_sha256"]
    intent = {"expected_artifact_identity": review_artifact_identity(terminal), "automated_authorization_confirmed": True,
              "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}
    with pytest.raises(HTTPException):
        ordinary.require_automated_delivery_authorization(terminal, intent)
    ordinary.require_automated_delivery_authorization(terminal, intent, pilot=True)
    for edition in _sealed_pair(terminal, intent, pilot=True):
        pages = PdfReader(BytesIO(edition.content)).pages
        assert len(pages) == 1 and DISCLOSURES[edition.locale] in pages[0].extract_text()

    from nico.self_serve_candidate import pilot_receipt
    original = pilot_receipt.fixture_package
    def altered_translation(identity, created_at):
        value = original(identity, created_at)
        if language == "en":
            value["json"]["stage_summaries"].append({"stage_id": "unobserved-scoring"})
        else:
            value["client_delivery_allowed"] = True
        return value
    monkeypatch.setattr(pilot_receipt, "fixture_package", altered_translation)
    failure = ("localized_assessment_truth_parity_mismatch" if language == "en"
               else "localized_artifact_approval_invalidation_failed")
    with pytest.raises(ValueError, match=failure):
        _sealed_pair(terminal, intent, pilot=True)


def test_private_namespace_excludes_ordinary_endpoints_and_wire_issuer():
    app = FastAPI()
    app.add_middleware(_PrivatePilotRoutes)
    for path in ("/requester/self-serve/start", "/internal/requester-reports/candidates", "/assessment/comprehensive-intake"):
        app.add_api_route(path, lambda: {"ok": True})
    with TestClient(app) as client:
        assert client.get("/internal/requester-pilot/self-serve/start").json() == {"ok": True}
        for path in ("/requester/self-serve/start", "/internal/requester-reports/candidates",
                     "/assessment/comprehensive-intake", "/docs"):
            assert client.get(path).status_code == 404


def test_private_rehearsal_requires_a_pinned_commit_before_opening_storage(tmp_path, monkeypatch):
    policy_file = tmp_path / "policy.json"
    scope = {"recipient_actor_id": 12, "app_id": 56, "installation_id": 34, "repository_id": 78}
    monkeypatch.setenv("NICO_REQUESTER_PILOT_ONLY", "1")
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setattr("scripts.requester_pilot._IsolatedPilotDatabase", lambda: pytest.fail("opened pilot storage"))

    policy_file.write_text(json.dumps({**scope, "policy": "ordinary-zero-review-en-es-MX-v2",
                                      "commit_source": "accepted_request"}))
    assert current_native_policy().commit_source == "accepted_request"
    with pytest.raises(RuntimeError, match="pilot_not_configured"):
        create_app()

    policy_file.write_text(json.dumps({**scope, "policy": "ordinary-zero-review-en-es-MX-v1", "commit_sha": "a" * 40}))
    assert current_native_policy(pilot=True).commit_sha == "a" * 40
    assert current_native_policy() == current_native_policy(pilot=True)


def test_dedicated_database_never_falls_back_to_ambient_connection(monkeypatch):
    import psycopg

    monkeypatch.delenv("NICO_REQUESTER_PILOT_ONLY", raising=False)
    with pytest.raises(RuntimeError, match="pilot_not_configured"):
        create_app()
    monkeypatch.delenv("NICO_REQUESTER_PILOT_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://unrelated@localhost/ordinary")
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: pytest.fail("opened an unscoped database"))
    with pytest.raises(KeyError):
        _IsolatedPilotDatabase()
    monkeypatch.setenv("NICO_REQUESTER_PILOT_DATABASE_URL", "postgresql://other@localhost/nico_requester_pilot")
    with pytest.raises(ValueError, match="isolated_requester_pilot_database_required"):
        _IsolatedPilotDatabase()
