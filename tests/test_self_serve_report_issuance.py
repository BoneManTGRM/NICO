"""Ordinary issuance requires original observations. Transport uses disclosed test receipts."""
import asyncio
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
import json
from secrets import token_urlsafe
import sqlite3
from time import monotonic
from unittest.mock import MagicMock

import httpx
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader

from nico import comprehensive_api_routes as ordinary
from nico import comprehensive_native_providers as native
from nico import comprehensive_native_providers_v5 as providers
from nico.candidate_phase1_workload_refinement_v1 import refine_candidate_review_workload
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result, create_comprehensive_run_record
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
from nico.self_serve_candidate import report_issuance
from nico.self_serve_candidate.issuer_policy import IssuerPolicy
from nico.self_serve_candidate.issuer_worker import native_issuer_client
from nico.self_serve_candidate.pilot_receipt import DISCLOSURES
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA, SqlRequesterPrefill
from nico.self_serve_candidate.provider_download import VerifiedSession
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.requester_reports import RequesterReports
from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA
from nico.self_serve_candidate.download_binding import Edition, Principal, private_download
from nico.self_serve_candidate.pair_retention import PhysicalPairReceipt, corroborate_pair, maintain_pair
from nico.self_serve_candidate.provider_download import RepositoryScope
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, BoundRun, RequesterReportStore
from tests.test_comprehensive_review_decision_v1 import _review_ready_record
from scripts.requester_pilot import InertPilotController
from tests.test_self_serve_requester_handoff import COMMIT, FORM, OWNER, SyntheticGitHub
from tests.test_v2_premium_report_renderer import _package


def eligible_requester_package(identity, report_id):
    """Build the ordinary report and its work counts from a clean synthetic scan."""
    language = identity["report_language"]
    document = _package(language)["json"]
    document["report_id"] = report_id
    document["identity"].update(identity)
    document["assessment"]["sections"] = [
        native._section("architecture_debt", "Architecture & Technical Debt", None, native.ARCHITECTURE_LIMIT, [])
    ]
    document["canonical_findings"] = []
    scanner = document["scanner_execution_records"][0]
    scanner.update(status="completed_no_findings", state="completed_no_findings", findings=[])
    register = providers.build_canonical_scanner_finding_register(
        {"scanner_results": [scanner], "snapshot_commit_sha": identity["commit_sha"]}, identity["commit_sha"],
    )
    document["assessment"]["canonical_scanner_finding_register"] = refine_candidate_review_workload(register)
    return rebuild_client_artifacts({"json": document, "report_id": report_id})


def eligible_requester_record(identity, report_id):
    record = create_comprehensive_run_record(authorized=True, **{k: identity[k] for k in (
        "run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id",
        "assessment_depth", "report_language",
    )})
    package = eligible_requester_package(record["identity"], report_id)
    for stage in COMPREHENSIVE_STAGES:
        result = {"status": "complete"}
        if stage == FINAL_REPORT_STAGE_ID:
            result.update(report_package=package, assessment=package["json"]["assessment"])
        record = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
    return record


def issuer_fixture(tmp_path, monkeypatch, *, automatic=False, pilot=False):
    run_id = "comprun_5251" + "e" * 28
    record = _review_ready_record()
    identity = record["identity"]
    identity.update(run_id=run_id, repository=FORM["repository"], commit_sha=COMMIT,
                    customer_id="github-user-12", project_id="github-repository-78")
    policy = IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=12,
                          app_id=56, installation_id=34, repository_id=78, commit_sha=identity["commit_sha"])
    policy_file = tmp_path / "fixture-delegation.json"
    if pilot:
        policy_file.write_text(policy.model_dump_json())
        monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
        monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
        record = create_comprehensive_run_record(authorized=True, **{key: identity[key] for key in (
            "run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id",
            "assessment_depth", "report_language",
        )})
    else:
        record = eligible_requester_record(identity, "synthetic-requester-edition")

    def connect():
        return sqlite3.connect(tmp_path / "issuance.sqlite")

    storage = ComprehensiveRunStore(connect, dialect="sqlite")
    storage.ensure_schema()
    with connect() as db:
        db.execute(SQLITE_SCHEMA)
        db.execute(GRANT_SCHEMA)
        db.execute(PREFILL_SCHEMA)
    controller = (InertPilotController(storage, policy) if pilot
                  else ComprehensiveApiController(ComprehensiveRunService(storage, {})))
    service = controller._service
    service._store.create(record)
    reservation = {"run_id": run_id, "provider": "github", "repository": identity["repository"],
                   "project_id": identity["project_id"], "customer_id": identity["customer_id"],
                   "requester_binding": {"actor_id": 12, "app_id": 56, "installation_id": 34,
                                         "repository_id": 78, "source_commit": identity["commit_sha"],
                                         "request_sha256": "sha256:" + "a" * 64}}
    if pilot:
        reservation["requester_binding"]["pilot"] = True
    lease = service.reserve_public_intake(run_id=run_id, request_sha256=ordinary._public_intake_request_sha256(reservation),
                                          payload=reservation)
    assert service.complete_public_intake(run_id=run_id, lease_id=lease["lease_id"], commit_sha=identity["commit_sha"])
    if pilot:
        controller.continue_run(run_id, {})
        record = service.load_read_only(run_id)
    reports = RequesterReportStore(connect, dialect="sqlite", pilot=pilot)
    provider = SyntheticGitHub()
    handoff = OrdinaryRequesterHandoff(
        resolve_target=None, accept=None, clock=monotonic, key=b"isolated requester transport test key",
        store=SqlRequesterPrefill(connect, dialect="sqlite", clock=monotonic),
        reports=RequesterReports(reports, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(provider)),
                                 pilot_scope=policy if pilot else None), pilot_scope=policy if pilot else None,
    )

    def resume():
        handoff._issue(VerifiedSession(OWNER, provider.tokens[OWNER]),
                       {"run_id": run_id, "accepted": True, "locale": "en"}, "/en")

    resume()
    app = FastAPI()
    app.state.comprehensive_api_controller = controller
    if pilot:
        app.state.requester_pilot_scope = policy
    app.state.synthetic_issuer_provider = provider
    app.state.synthetic_issuer_handoff = handoff
    app.state.synthetic_issuer_resume = resume
    app.include_router(report_issuance.requester_issuance_router(
        reports, automatic=automatic, pilot=pilot, authorize_requester=handoff.can_issue_reports))
    url = "/internal/requester-reports/" + run_id + "/"
    sara, generic = token_urlsafe(24), token_urlsafe(24)
    monkeypatch.setenv("NICO_SARA_OPERATOR_PASSWORD", sara)
    monkeypatch.setenv("NICO_COMPREHENSIVE_OPERATOR_PASSWORD", generic)
    principal = Principal("https://github.com", "12")

    return app, reports, record, url, sara, generic, principal


def test_disabled_native_issuer_denies_even_former_operator_credentials(tmp_path, monkeypatch):
    app, store, record, url, former, generic, principal = issuer_fixture(tmp_path, monkeypatch)
    with TestClient(app) as client:
        for value in (former, generic):
            client.headers.update({"x-nico-admin-token": value})
            for action in ("inspect", "prepare", "activate", "revoke"):
                reply = client.get(url + action) if action == "inspect" else client.post(url + action, json={})
                assert reply.status_code in (403, 404)
    assert not store.available_locales(store.bound_run(record["identity"]["run_id"], principal))


def test_ordinary_issuer_denies_completed_projection_without_original_observations(tmp_path, monkeypatch):
    app, reports, record, url, _, _, principal = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    run_id = record["identity"]["run_id"]
    policy = IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=12,
                          app_id=56, installation_id=34, repository_id=78, commit_sha=record["identity"]["commit_sha"])
    policy_file = tmp_path / "ordinary-delegation.json"
    policy_file.write_text(policy.model_dump_json())
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    render_attempts = []
    monkeypatch.setattr(report_issuance, "_sealed_pair", lambda *args, **kwargs: render_attempts.append(True))
    principal_id = int(principal.subject)
    assert app.state.synthetic_issuer_handoff.can_issue_reports(run_id, principal_id)

    async def scenario():
        async with native_issuer_client(app) as client:
            inspection = await client.get(url + "inspect")
            assert inspection.status_code == 200
            intent = {"recipient_actor_id": principal_id,
                      "expected_artifact_identity": inspection.json()["expected_artifact_identity"],
                      "policy_scope": policy.model_dump(), "automated_authorization_confirmed": True,
                      "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}
            ordinary.require_automated_delivery_authorization(record, intent)
            assert (await client.post(url + "prepare", json=intent)).status_code == 409
            for locale in ("en", "es-MX"):
                assert (await client.post(url + "read-" + locale, json=intent)).status_code == 409
            assert not render_attempts
            assert not reports.prepared_pair(record=record, recipient=principal, policy=policy)
            assert not reports.available_locales(reports.bound_run(run_id, principal))
    asyncio.run(scenario())


def test_fixture_issuer_activates_only_the_exact_disclosed_test_receipts(tmp_path, monkeypatch):
    app, reports, record, url, _, _, principal = issuer_fixture(tmp_path, monkeypatch, automatic=True, pilot=True)
    for name in ("NICO_SARA_OPERATOR_PASSWORD", "NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "NICO_ADMIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run_id = record["identity"]["run_id"]
    policy = {"policy": "ordinary-zero-review-en-es-MX-v1", "recipient_actor_id": 12,
              "app_id": 56, "installation_id": 34, "repository_id": 78, "commit_sha": record["identity"]["commit_sha"]}
    policy_file = tmp_path / "delegation.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")

    async def scenario():
        async with native_issuer_client(app) as client:
            selected = await client.get(url + "inspect")
            assert selected.status_code == 200
            approved_input = {key: selected.json()[key] for key in ("recipient_actor_id", "expected_artifact_identity")}
            intent = {**approved_input, "policy_scope": policy, "automated_authorization_confirmed": True,
                      "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}
            for changed in ({"recipient_actor_id": 99}, {"exact_artifact_confirmed": False},
                            {"expected_artifact_identity": {"revision": 0}}):
                assert (await client.post(url + "prepare", json=intent | changed)).status_code == 409
            provider = app.state.synthetic_issuer_provider
            provider.revoked.add(OWNER)
            assert (await client.post(url + "prepare", json=intent)).status_code == 409
            provider.revoked.clear()
            prepared = await client.post(url + "prepare", json=intent)
            assert prepared.status_code == 200, prepared.text
            seals = prepared.json()["editions"]
            assert set(seals) == {"en", "es-MX"}
            bound = reports.bound_run(run_id, principal)
            assert not reports.available_locales(bound)
            provider.admin = False
            assert (await client.post(url + "read-en", json=intent)).status_code == 409
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            provider.admin = True
            handoff = app.state.synthetic_issuer_handoff
            handoff._revoke(handoff.native_session_key(run_id, OWNER))
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            app.state.synthetic_issuer_resume()
            with monkeypatch.context() as blocked:
                blocked.setattr(ordinary, "_canonical_review_queue_register", lambda _: ({}, {}))
                assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
                assert not reports.available_locales(bound)

            def no_render(*args, **kwargs):
                raise AssertionError("Existing approved bytes must be reused")

            monkeypatch.setattr(report_issuance, "_sealed_pair", no_render)
            assert (await client.post(url + "prepare", json=intent)).json()["editions"] == seals
            wrong = {**seals, "en": seals["es-MX"]}
            assert (await client.post(url + "activate", json=intent | {"editions": wrong})).status_code == 409
            # Reuse requires both retained receipt bodies to match their approved seals.
            key = (run_id, record["revision"], "es-MX")
            with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
                where = "WHERE run_id=? AND revision=? AND locale=?"
                (original,) = db.execute("SELECT content FROM nico_self_serve_retained_editions " + where, key).fetchone()
                update = "UPDATE nico_self_serve_retained_editions SET content=? " + where
                changed = original[:-1] + bytes([original[-1] ^ 1])
                db.execute(update, (changed, *key))
                db.commit()
                assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
                assert not reports.available_locales(bound)
                db.execute(update, (original, *key))
            approved = await client.post(url + "activate", json=intent | {"editions": seals})
            assert approved.json() == {"state": "active", "human_reviewed": False}
            for locale, label in (("en", "Human reviewed NO"), ("es-MX", "Revisión humana NO")):
                blob = private_download(principal, Edition(run_id, locale), store=reports.for_authorized_run(bound))
                assert blob.headers["Content-Language"] == locale
                assert sha256(blob.content).hexdigest() == seals[locale]["sha256"]
                text = " ".join(PdfReader(BytesIO(blob.content)).pages[0].extract_text().split())
                assert label in text and DISCLOSURES[locale] in text
            revoked = await client.post(url + "revoke", json={"revision": record["revision"]})
            assert revoked.status_code == 200
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            assert not reports.available_locales(bound)

    asyncio.run(scenario())


@pytest.mark.parametrize("operation", ["confirm", "corroborate", "expire"])
@pytest.mark.parametrize(("revision", "stored_start"), [
    pytest.param(1, "2000-01-01T00:00:00Z", id="original"),
    pytest.param(True, "2000-01-01T00:00:00Z", id="boolean-revision"),
    pytest.param(1.0, "2000-01-01T00:00:00Z", id="float-revision"),
    pytest.param(1, "2000-01-01T00:00:01Z", id="changed-verification-time"),
])
def test_pair_retention_binds_revision_and_original_time(operation, revision, stored_start, monkeypatch):
    start = "2000-01-01T00:00:00Z"
    scope = RepositoryScope(repository_id=78, installation_id=34, app_id=56)
    run = BoundRun(run_id="comprun_5251" + "e" * 28, actor_id=12, scope=scope, repository="owner/repo",
                   commit="a" * 40, request_digest="sha256:" + "b" * 64, revision=1,
                   integrity="c" * 64, status="review_required", terminal=True)
    pdfs = {"en": b"%PDF-en", "es-MX": b"%PDF-es-MX"}
    seals = {locale: {"sha256": sha256(pdf).hexdigest(), "size": len(pdf)} for locale, pdf in pdfs.items()}
    receipt = PhysicalPairReceipt(run_id=run.run_id, revision=run.revision, actor_id=run.actor_id,
                                  **asdict(scope), commit_sha=run.commit, verified_at_utc=start, editions=seals)
    authority = {**asdict(run), "issuer": "nico", "revision": revision, "physical_pair_verified_at_utc": stored_start}

    if operation == "confirm" and type(revision) is not int:
        # An invalid initial grant must never acquire its first verification timestamp.
        del authority["physical_pair_verified_at_utc"]

    # Both operator entry points receive the same grant. Record every attempted statement,
    # including anything attempted before a transaction would otherwise roll back.
    conn = MagicMock()
    conn.autocommit = False
    conn.__enter__.return_value = conn
    cur = conn.cursor.return_value
    cur.__enter__.return_value = cur
    cur.rowcount = 1
    grant = ("active", json.dumps(authority), json.dumps(seals))
    editions = [(seals[locale]["sha256"], len(pdf), pdf) for locale, pdf in pdfs.items()]
    cur.fetchone.side_effect = [grant, *editions]
    cur.fetchall.return_value = [(locale, seal["sha256"], seal["size"]) for locale, seal in seals.items()]
    monkeypatch.setattr(RequesterReportStore, "_bound", lambda self, cursor, run_id: run)

    def operate():
        if operation == "corroborate":
            return corroborate_pair(lambda: conn, receipt)
        return maintain_pair(lambda: conn, receipt, operation=operation)

    if type(revision) is not int or stored_start != start:
        error = "verification_time_mismatch" if stored_start != start else (
            "retention_binding_mismatch" if operation == "corroborate" else "retention_grant_mismatch"
        )
        with pytest.raises(ValueError, match=f"^{error}$"):
            operate()
    else:
        result = operate()
        assert result["verified_at_utc"] == start
        assert result["expires_at_utc"] == "2000-01-02T00:00:00Z"
        if operation == "corroborate":
            assert result["phase"] == "expired_pending_cleanup"
        if operation == "expire":
            writes = [call.args for call in cur.execute.call_args_list if call.args[0].lstrip().startswith("UPDATE")]
            (statement, (payload, run_id, stored_revision)), = writes
            assert "SET state='revoked'" in statement
            assert (run_id, stored_revision) == (receipt.run_id, receipt.revision)
            assert json.loads(payload)["physical_pair_verified_at_utc"] == start
            deletes = [call.args[1] for call in cur.execute.call_args_list if call.args[0].lstrip().startswith("DELETE")]
            assert deletes == [(run_id, stored_revision, locale, seal["sha256"], seal["size"])
                               for locale, seal in seals.items()]
            return
    assert all(call.args[0].lstrip().startswith(("SELECT ", "SET TRANSACTION ")) for call in cur.execute.call_args_list)
