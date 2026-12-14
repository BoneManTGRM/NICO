"""NICO seals a synthetic bilingual pair and serves only its active private editions."""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
from secrets import token_urlsafe
import sqlite3

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader

from nico import comprehensive_api_routes as ordinary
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
from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA
from nico.self_serve_candidate.download_binding import Edition, Principal, private_download
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from tests.test_comprehensive_review_decision_v1 import _review_ready_record
from tests.test_v2_premium_report_renderer import _package


def eligible_requester_package(identity, report_id, *, native=None):
    """Build the ordinary report and its work counts from a clean synthetic scan."""
    language = identity["report_language"]
    document = _package(language)["json"]
    document["report_id"] = report_id
    document["identity"].update(identity)
    document["canonical_findings"] = []
    scanner = document["scanner_execution_records"][0]
    scanner.update(status="completed_no_findings", state="completed_no_findings", findings=[])
    if native:
        document["repository_evidence"] = {"inventory_paths": native["paths"]}
        if native["scanner"]:
            scanner = native["scanner"]
            document["scanner_execution_records"] = [scanner]
            document["identity"]["scan_id"] = scanner["scan_id"]
    register = providers.build_canonical_scanner_finding_register(
        {"scanner_results": [scanner], "snapshot_commit_sha": identity["commit_sha"]}, identity["commit_sha"],
    )
    document["assessment"]["canonical_scanner_finding_register"] = refine_candidate_review_workload(register)
    return rebuild_client_artifacts({"json": document, "report_id": report_id})


def owned_source_stages(commit, *, tree="b" * 40, paths=("owned.py",)):
    from nico.snapshot_execution_inputs import execution_input_manifest

    snapshot = {"status": "attached", "exact_commit_verified": True, "commit_sha": commit, "tree_sha": tree}
    profile = {"tree_sha": tree, "tree_collection_succeeded": True, "tree_truncated": False, "tree_paths": list(paths)}
    return {
        "immutable_repository_snapshot": {"snapshot": snapshot},
        "repository_and_delivery_evidence": {
            "repository_evidence": {"execution_input_manifest": execution_input_manifest(profile, snapshot)}},
    }


def eligible_requester_record(identity, report_id):
    record = create_comprehensive_run_record(authorized=True, **{k: identity[k] for k in (
        "run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id",
        "assessment_depth", "report_language",
    )})
    package = eligible_requester_package(record["identity"], report_id)
    source = owned_source_stages(identity["commit_sha"])
    for stage in COMPREHENSIVE_STAGES:
        result = {"status": "complete", **source.get(stage, {})}
        if stage == FINAL_REPORT_STAGE_ID:
            result.update(report_package=package, assessment=package["json"]["assessment"])
        record = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
    return record


def issuer_fixture(tmp_path, monkeypatch, *, automatic=False):
    run_id = "comprun_5251" + "e" * 28
    record = _review_ready_record()
    identity = record["identity"]
    identity.update(run_id=run_id, customer_id="github-user-12", project_id="github-repository-78")
    record = eligible_requester_record(identity, "synthetic-requester-edition")

    def connect():
        return sqlite3.connect(tmp_path / "issuance.sqlite")

    storage = ComprehensiveRunStore(connect, dialect="sqlite")
    storage.ensure_schema()
    with connect() as db:
        db.execute(SQLITE_SCHEMA)
        db.execute(GRANT_SCHEMA)
    service = ComprehensiveRunService(storage, {})
    service._store.create(record)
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


def _enable_issuer(tmp_path, monkeypatch, record):
    policy = {"policy": "ordinary-zero-review-en-es-MX-v1", "recipient_actor_id": 12,
              "app_id": 56, "installation_id": 34, "repository_id": 78, "commit_sha": record["identity"]["commit_sha"]}
    policy_file = tmp_path / "delegation.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    return policy


def test_missing_cpp_native_evidence_blocks_requester_prepare(tmp_path, monkeypatch):
    from scripts.qualify_cpp_full_project_control import FIXTURE

    ordinary_package = _package

    def owned_source_package(language):
        package = ordinary_package(language)
        package["json"]["repository_evidence"] = {"inventory_paths": sorted(FIXTURE)}
        return package

    monkeypatch.setattr(__name__ + "._package", owned_source_package)
    app, reports, record, url, _, _, principal = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    policy = _enable_issuer(tmp_path, monkeypatch, record)

    async def scenario():
        async with native_issuer_client(app) as client:
            selected = await client.get(url + "inspect")
            assert selected.status_code == 200
            intent = {key: selected.json()[key] for key in ("recipient_actor_id", "expected_artifact_identity")}
            intent.update(policy_scope=policy, automated_authorization_confirmed=True,
                          exact_artifact_confirmed=True, automated_disclosure_confirmed=True)
            reply = await client.post(url + "prepare", json=intent)
            assert reply.status_code == 409
            assert reply.json() == {"reason": "issuance_unavailable"}
            with pytest.raises(HTTPException) as denied:
                ordinary.require_automated_delivery_authorization(record, intent)
            assert denied.value.detail["code"] == "automated_delivery_cpp_native_evidence_incomplete"

    asyncio.run(scenario())
    assert not reports.prepared_pair(record=record, recipient=principal, policy=IssuerPolicy.model_validate(policy))
    assert not reports.available_locales(reports.bound_run(record["identity"]["run_id"], principal))


def test_nico_activates_only_the_exact_prepared_pair(tmp_path, monkeypatch):
    app, reports, record, url, _, _, principal = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    for name in ("NICO_SARA_OPERATOR_PASSWORD", "NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "NICO_ADMIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run_id = record["identity"]["run_id"]
    policy = _enable_issuer(tmp_path, monkeypatch, record)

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
            prepared = await client.post(url + "prepare", json=intent)
            assert prepared.status_code == 200, prepared.text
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


def test_progress_withdraws_only_the_missing_or_corrupt_active_edition(tmp_path, monkeypatch):
    from nico.self_serve_candidate.bilingual_seal import RetainedEdition
    from nico.self_serve_candidate.download_binding import DownloadUnavailable
    from nico.self_serve_candidate.sealed_readback import SealedPdf

    _, reports, record, _, _, _, principal = issuer_fixture(tmp_path, monkeypatch)
    run = reports.bound_run(record["identity"]["run_id"], principal)
    read = reports.for_authorized_run(run)
    # A legacy grant stays usable after the requester service switches issuer.
    editions = []
    for locale in ("en", "es-MX"):
        content = b"%PDF-" + locale.encode()
        editions.append(RetainedEdition(locale, SealedPdf(sha256(content).hexdigest(), len(content)), content))
    reports.prepare_pair(record=record, recipient=principal, editions=tuple(editions))
    assert reports.available_locales(run) == []
    reports.activate_pair(record=record, recipient=principal, expected={e.locale: e.binding for e in editions})
    assert reports.available_locales(run) == ["en", "es-MX"]
    for damaged, intact in (editions, editions[::-1]):
        with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
            db.execute("UPDATE nico_self_serve_retained_editions SET content=? WHERE locale=?",
                       (damaged.content[:-1] + b"!", damaged.locale))
            db.commit()
            assert reports.available_locales(run) == [intact.locale]
            with pytest.raises(DownloadUnavailable):
                private_download(principal, Edition(run.run_id, damaged.locale), store=read)
            assert private_download(principal, Edition(run.run_id, intact.locale), store=read).content == intact.content
            db.execute("UPDATE nico_self_serve_retained_editions SET content=? WHERE locale=?",
                       (damaged.content, damaged.locale))
    with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
        db.execute("DELETE FROM nico_self_serve_retained_editions WHERE locale='en'")
    assert reports.available_locales(run) == ["es-MX"]
    assert reports.revoke_pair(run_id=run.run_id, revision=run.revision)
    assert reports.available_locales(run) == []
