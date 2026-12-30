"""NICO seals a synthetic bilingual pair and serves only its active private editions."""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
from secrets import token_urlsafe
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader

from nico import comprehensive_api_routes as ordinary
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_run_record import create_comprehensive_run_record
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate import report_issuance
from nico.self_serve_candidate.issuer_worker import native_issuer_client
from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA
from nico.self_serve_candidate.download_binding import Edition, Principal, private_download
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from tests.test_comprehensive_review_decision_v1 import _review_ready_record
from nico.source_function_witness_v1 import STORE_STATE_KEY
from tests.requester_issuance_fixture import LocalScans, finish


def issuer_fixture(tmp_path, monkeypatch, *, automatic=False):
    run_id = "comprun_5251" + "e" * 28
    record = _review_ready_record()
    identity = record["identity"]
    identity.update(run_id=run_id, customer_id="github-user-12", project_id="github-repository-78")
    record = create_comprehensive_run_record(authorized=True, **identity)

    def connect():
        return sqlite3.connect(tmp_path / "issuance.sqlite")

    storage = ComprehensiveRunStore(connect, dialect="sqlite")
    storage.ensure_schema()
    with connect() as db:
        db.execute(SQLITE_SCHEMA)
        db.execute(GRANT_SCHEMA)
    service = ComprehensiveRunService(storage, {})
    record = finish(storage, storage.create(record), LocalScans(tmp_path, monkeypatch),
                    "synthetic-requester-edition")
    reservation = {"run_id": run_id, "provider": "github", "repository": identity["repository"],
                   "project_id": identity["project_id"], "customer_id": identity["customer_id"],
                   "requester_binding": {"actor_id": 12, "app_id": 56, "installation_id": 34,
                                         "repository_id": 78, "source_commit": identity["commit_sha"],
                                         "request_sha256": "sha256:" + "a" * 64}}
    lease = service.reserve_public_intake(run_id=run_id, request_sha256=ordinary._public_intake_request_sha256(reservation),
                                          payload=reservation)
    assert service.complete_public_intake(run_id=run_id, lease_id=lease["lease_id"], commit_sha=identity["commit_sha"])
    reports = RequesterReportStore(connect, dialect="sqlite")
    app = FastAPI()
    setattr(app.state, STORE_STATE_KEY, storage)
    app.state.comprehensive_api_controller = ComprehensiveApiController(service)
    app.include_router(report_issuance.requester_issuance_router(reports, automatic=automatic))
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


def test_nico_activates_only_the_exact_prepared_pair(tmp_path, monkeypatch):
    app, reports, record, url, _, _, principal = issuer_fixture(tmp_path, monkeypatch, automatic=True)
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
            # Observe the unmodified positive path. Keep exceptions private even on failure.
            progress = []

            def observe(module, name):
                original = getattr(module, name)

                def checked(*args, **kwargs):
                    progress.append(name)
                    try:
                        return original(*args, **kwargs)
                    except Exception as error:
                        # Only static NICO code locations. Never include exception text or frame locals.
                        cause = error.__context__ or error
                        trace = cause.__traceback__
                        while trace is not None:
                            module_name = trace.tb_frame.f_globals.get("__name__", "")
                            if module_name.startswith("nico."):
                                progress.append((module_name, trace.tb_lineno))
                            trace = trace.tb_next
                        raise

                scoped.setattr(module, name, checked)

            with monkeypatch.context() as scoped:
                observe(ordinary, "require_automated_delivery_authorization")
                for name in ("_verify_automatic_report", "_assemble_target",
                             "_prepare_automated_delivery_pdf", "_verify_certificate"):
                    observe(report_issuance, name)
                observe(reports, "prepare_pair")
                prepared = await client.post(url + "prepare", json=intent)
            assert prepared.status_code == 200, (prepared.text, progress)
            assert progress == [
                "require_automated_delivery_authorization", "_verify_automatic_report",
                "prepare_pair", "_assemble_target", "require_automated_delivery_authorization",
                "_prepare_automated_delivery_pdf", "_verify_certificate",
                "_prepare_automated_delivery_pdf", "_verify_certificate",
            ]
            seals = prepared.json()["editions"]
            assert set(seals) == {"en", "es-MX"}
            bound = reports.bound_run(run_id, principal)
            assert not reports.available_locales(bound)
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
            approved = await client.post(url + "activate", json=intent | {"editions": seals})
            assert approved.json() == {"state": "active", "human_reviewed": False}
            for locale, label in (("en", "Human reviewed NO"), ("es-MX", "Revisión humana NO")):
                blob = private_download(principal, Edition(run_id, locale), store=reports.for_authorized_run(bound))
                assert blob.headers["Content-Language"] == locale
                assert sha256(blob.content).hexdigest() == seals[locale]["sha256"]
                text = " ".join(PdfReader(BytesIO(blob.content)).pages[0].extract_text().split())
                assert label in text
            revoked = await client.post(url + "revoke", json={"revision": record["revision"]})
            assert revoked.status_code == 200
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            assert not reports.available_locales(bound)

    asyncio.run(scenario())
