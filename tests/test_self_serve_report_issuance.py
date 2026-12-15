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
from nico import comprehensive_native_providers_v5 as providers
from nico.candidate_phase1_workload_refinement_v1 import refine_candidate_review_workload
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result, create_comprehensive_run_record
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
from nico.self_serve_candidate import report_issuance
from nico.self_serve_candidate.issuer_worker import native_issuer_client
from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA
from nico.self_serve_candidate.download_binding import Edition, Principal, private_download
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from tests.test_comprehensive_review_decision_v1 import _review_ready_record
from tests.test_v2_premium_report_renderer import _package


def eligible_requester_package(identity, report_id):
    """Build the ordinary report and its work counts from a clean synthetic scan."""
    language = identity["report_language"]
    document = _package(language)["json"]
    document["report_id"] = report_id
    document["identity"].update(identity)
    document["canonical_findings"] = []
    scanner = document["scanner_execution_records"][0]
    scanner.update(status="completed_no_findings", state="completed_no_findings", findings=[])
    register = providers.build_canonical_scanner_finding_register(
        {"scanner_results": [scanner], "snapshot_commit_sha": identity["commit_sha"]}, identity["commit_sha"],
    )
    document["assessment"]["canonical_scanner_finding_register"] = refine_candidate_review_workload(register)
    return rebuild_client_artifacts({"json": document, "report_id": report_id})


def eligible_requester_record(identity, report_id, *, pilot=False, snapshot=None):
    record = create_comprehensive_run_record(authorized=True, **{k: identity[k] for k in (
        "run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id",
        "assessment_depth", "report_language",
    )})
    if pilot:
        from scripts.requester_pilot import _fixture_package

        package = _fixture_package(record["identity"], record["created_at"])
    else:
        package = eligible_requester_package(record["identity"], report_id)
    for stage in COMPREHENSIVE_STAGES:
        result = {"status": "complete"}
        if stage == "immutable_repository_snapshot" and snapshot is not None:
            result["snapshot"] = snapshot
        if pilot:
            result["requester_pilot_fixture"] = True
        if stage == FINAL_REPORT_STAGE_ID:
            result.update(report_package=package, assessment=package["json"]["assessment"])
        record = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
    return record


def issuer_fixture(tmp_path, monkeypatch, *, automatic=False, pilot=False, local_source=None):
    run_id = "comprun_5251" + "e" * 28
    record = _review_ready_record()
    identity = record["identity"]
    identity.update(run_id=run_id, customer_id="github-user-12", project_id="github-repository-78")
    snapshot = None
    if local_source is not None:
        import subprocess
        from nico.repository_snapshot import repository_snapshot_id

        # Read one owned Git object. Let the original final-stage write determine
        # source policy. This supplies neither scoring evidence nor approval.
        commit, tree = subprocess.check_output(
            ["git", "-C", str(local_source), "show", "-s", "--format=%H %T", "HEAD"],
            text=True,
        ).split()
        identity["commit_sha"] = commit
        snapshot = {
            "status": "attached", "snapshot_id": repository_snapshot_id(run_id, identity["repository"]),
            "run_id": run_id, "repository": identity["repository"], "commit_sha": commit,
            "tree_sha": tree, "customer_id": identity["customer_id"], "project_id": identity["project_id"],
        }
    record = eligible_requester_record(identity, "synthetic-requester-edition", pilot=pilot, snapshot=snapshot)

    return _issuer_for_record(tmp_path, monkeypatch, record, automatic=automatic, pilot=pilot)


def _issuer_for_record(tmp_path, monkeypatch, record, *, automatic, pilot=False):
    identity = record["identity"]
    run_id = identity["run_id"]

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
    if pilot:
        reservation["requester_binding"]["pilot"] = True
    lease = service.reserve_public_intake(run_id=run_id, request_sha256=ordinary._public_intake_request_sha256(reservation),
                                          payload=reservation)
    assert service.complete_public_intake(run_id=run_id, lease_id=lease["lease_id"], commit_sha=identity["commit_sha"])
    reports = RequesterReportStore(connect, dialect="sqlite", pilot=pilot)
    app = FastAPI()
    app.state.comprehensive_api_controller = ComprehensiveApiController(service)
    app.include_router(report_issuance.requester_issuance_router(reports, automatic=automatic, pilot=pilot))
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


def test_unscored_requester_cannot_prepare_or_activate_a_new_pair(tmp_path, monkeypatch):
    _exercise_requester_pair(tmp_path, monkeypatch, check_score_gate=True)


def test_nico_activates_only_the_exact_prepared_pair(tmp_path, monkeypatch):
    _exercise_requester_pair(tmp_path, monkeypatch, check_score_gate=False)


def _exercise_requester_pair(tmp_path, monkeypatch, *, check_score_gate):
    import pytest
    from nico import declared_python_policy_v1, final_score_delivery_v1

    from tests.offline_seven_controls_fixture import scored_review_record

    record = scored_review_record(
        monkeypatch, tmp_path, automated=True, requester_run_id="comprun_5251" + "e" * 28,
    )
    app, reports, record, url, _, _, principal = _issuer_for_record(tmp_path, monkeypatch, record, automatic=True)
    if check_score_gate:
        # Preserve a genuinely unscored draft on the same source. Keep the two
        # stores isolated so a denied request cannot inherit a measured grant.
        draft = eligible_requester_record(
            record["identity"], "synthetic-requester-edition",
            snapshot=record["stage_results"]["immutable_repository_snapshot"]["snapshot"],
        )
        drafts = tmp_path / "unscored"
        drafts.mkdir()
        draft_app, draft_store, _, _, _, _, _ = _issuer_for_record(drafts, monkeypatch, draft, automatic=True)
    for name in ("NICO_SARA_OPERATOR_PASSWORD", "NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "NICO_ADMIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run_id = record["identity"]["run_id"]
    policy = {"policy": "ordinary-zero-review-en-es-MX-v1", "recipient_actor_id": 12,
              "app_id": 56, "installation_id": 34, "repository_id": 78, "commit_sha": record["identity"]["commit_sha"]}
    policy_file = tmp_path / "delegation.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")

    def intent_for(selected):
        approved = {key: selected.json()[key] for key in ("recipient_actor_id", "expected_artifact_identity")}
        return {**approved, "policy_scope": policy, "automated_authorization_confirmed": True,
                "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}

    async def scenario():
        if check_score_gate:
            async with native_issuer_client(draft_app) as client:
                selected = await client.get(url + "inspect")
                assert selected.status_code == 200
                draft_intent = intent_for(selected)
                ordinary.require_automated_delivery_authorization(draft, draft_intent)
                with pytest.raises(ValueError, match="^ordinary_final_seven_controls_required$"):
                    final_score_delivery_v1.require_final_seven_controls(draft)
                assert (await client.post(url + "prepare", json=draft_intent)).status_code == 409
                assert not draft_store.available_locales(draft_store.bound_run(run_id, principal))

        async with native_issuer_client(app) as client:
            selected = await client.get(url + "inspect")
            assert selected.status_code == 200
            intent = intent_for(selected)
            for changed in ({"recipient_actor_id": 99}, {"exact_artifact_confirmed": False},
                            {"expected_artifact_identity": {"revision": 0}}):
                assert (await client.post(url + "prepare", json=intent | changed)).status_code == 409
            bound = reports.bound_run(run_id, principal)
            ordinary.require_automated_delivery_authorization(record, intent)
            final_score_delivery_v1.require_final_seven_controls(record)
            prepared = await client.post(url + "prepare", json=intent)
            if prepared.status_code != 200:
                # A rejected final write must roll back both languages and the grant.
                with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
                    assert db.execute("SELECT COUNT(*) FROM nico_self_serve_report_grants").fetchone() == (0,)
                    assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (0,)
            assert prepared.status_code == 200, prepared.text
            seals = prepared.json()["editions"]
            assert set(seals) == {"en", "es-MX"}
            assert not reports.available_locales(bound)
            if check_score_gate:
                # Neither previously prepared edition can outlive its approval.
                with monkeypatch.context() as unavailable:
                    unavailable.setattr(declared_python_policy_v1, "_ADOPTED", None)
                    with pytest.raises(ValueError, match="^ordinary_final_seven_controls_required$"):
                        final_score_delivery_v1.require_final_seven_controls(record)
                    assert (await client.post(url + "prepare", json=intent)).status_code == 409
                    assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
                    assert not reports.available_locales(bound)
                return
            with monkeypatch.context() as prior:
                with monkeypatch.context() as blocked:
                    blocked.setattr(ordinary, "_canonical_review_queue_register", lambda _: ({}, {}))
                    assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
                    assert not reports.available_locales(bound)

                def no_render(*args, **kwargs):
                    raise AssertionError("Existing approved bytes must be reused")

                prior.setattr(report_issuance, "_sealed_pair", no_render)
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
