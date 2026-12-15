"""NICO seals a synthetic bilingual pair and serves only its active private editions."""
import asyncio
import base64
from hashlib import sha256
from io import BytesIO
import json
from secrets import token_urlsafe
import sqlite3
import subprocess

import pytest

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
from nico.final_score_delivery_v1 import require_final_seven_controls
from nico.self_serve_candidate import report_issuance
from nico.self_serve_candidate.issuer_policy import IssuerPolicy
from nico.self_serve_candidate.issuer_worker import native_issuer_client
from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA
from nico.self_serve_candidate.download_binding import DownloadUnavailable, Edition, Principal, private_download
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from nico.self_serve_candidate.sealed_readback import SealedPdf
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


def unscored_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    git = ["git", "-C", str(source), "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git, "init", "-q"], check=True)
    (source / "README.md").write_text("NICO offline denial fixture\n", encoding="utf-8")
    subprocess.run([*git, "add", "README.md"], check=True)
    subprocess.run([*git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-qm", "Owned input for the unscored report check"], check=True)
    return source


def issuer_fixture(tmp_path, monkeypatch, *, automatic=False, pilot=False, local_source=None):
    run_id = "comprun_5251" + "e" * 28
    record = _review_ready_record()
    identity = record["identity"]
    identity.update(run_id=run_id, customer_id="github-user-12", project_id="github-repository-78")
    snapshot = None
    if local_source is not None:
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
    def connect():
        return sqlite3.connect(tmp_path / "issuance.sqlite")

    storage = ComprehensiveRunStore(connect, dialect="sqlite")
    storage.ensure_schema()
    with connect() as db:
        db.execute(SQLITE_SCHEMA)
        db.execute(GRANT_SCHEMA)
    service = ComprehensiveRunService(storage, {})
    reserve_fixture_record(service, record, pilot=pilot)
    reports = RequesterReportStore(connect, dialect="sqlite", pilot=pilot)
    app = issuer_app(service, reports, automatic=automatic)
    url = "/internal/requester-reports/" + record["identity"]["run_id"] + "/"
    sara, generic = token_urlsafe(24), token_urlsafe(24)
    monkeypatch.setenv("NICO_SARA_OPERATOR_PASSWORD", sara)
    monkeypatch.setenv("NICO_COMPREHENSIVE_OPERATOR_PASSWORD", generic)
    principal = Principal("https://github.com", "12")

    return app, reports, record, url, sara, generic, principal


def reserve_fixture_record(service, record, *, pilot=False):
    identity = record["identity"]
    run_id = identity["run_id"]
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


def issuer_app(service, reports, *, automatic=True):
    app = FastAPI()
    app.state.comprehensive_api_controller = ComprehensiveApiController(service)
    app.include_router(report_issuance.requester_issuance_router(reports, automatic=automatic, pilot=reports.pilot))
    return app


def test_disabled_native_issuer_denies_even_former_operator_credentials(tmp_path, monkeypatch):
    app, store, record, url, former, generic, principal = issuer_fixture(tmp_path, monkeypatch)
    with TestClient(app) as client:
        for value in (former, generic):
            client.headers.update({"x-nico-admin-token": value})
            for action in ("inspect", "prepare", "activate", "revoke"):
                reply = client.get(url + action) if action == "inspect" else client.post(url + action, json={})
                assert reply.status_code in (403, 404)
    assert not store.available_locales(store.bound_run(record["identity"]["run_id"], principal))


def issuer_policy(tmp_path, monkeypatch, record):
    for name in ("NICO_SARA_OPERATOR_PASSWORD", "NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "NICO_ADMIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    policy = IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=12,
                          app_id=56, installation_id=34, repository_id=78, commit_sha=record["identity"]["commit_sha"])
    policy_file = tmp_path / "delegation.json"
    policy_file.write_text(policy.model_dump_json())
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    return policy


async def issuance_intent(client, url, policy, record):
    selected = await client.get(url + "inspect")
    assert selected.status_code == 200
    assert selected.json()["commit_sha"] == record["identity"]["commit_sha"]
    assert selected.json()["repository"] == record["identity"]["repository"]
    approved = {key: selected.json()[key] for key in ("recipient_actor_id", "expected_artifact_identity")}
    intent = {**approved, "policy_scope": policy.model_dump(), "automated_authorization_confirmed": True,
              "exact_artifact_confirmed": True, "automated_disclosure_confirmed": True}
    ordinary.require_automated_delivery_authorization(record, intent)
    return intent


def assert_private(reports, bound):
    assert not reports.available_locales(bound)
    for locale in ("en", "es-MX"):
        with pytest.raises(DownloadUnavailable):
            private_download(bound.principal, Edition(bound.run_id, locale), store=reports.for_authorized_run(bound))


def _assert_empty(tmp_path):
    with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_report_grants").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (0,)


def test_unscored_requester_cannot_prepare_or_activate_a_new_pair(tmp_path, monkeypatch):
    from nico.comprehensive_run_record import REQUESTER_SOURCE_POLICY

    app, reports, record, url, _, _, principal = issuer_fixture(
        tmp_path, monkeypatch, automatic=True, local_source=unscored_source(tmp_path),
    )
    policy = issuer_policy(tmp_path, monkeypatch, record)
    bound = reports.bound_run(record["identity"]["run_id"], principal)
    final = record["stage_results"][FINAL_REPORT_STAGE_ID]
    assert final["requester_source_policy"] == REQUESTER_SOURCE_POLICY
    # Well-formed proposed seals exercise admission before any lookup of
    # prepared bytes. They are request parameters, never stored receipts.
    seals = {}
    for lang in ("en", "es-MX"):
        draft = (final["report_package"] if lang == "en" else
                 eligible_requester_package(dict(record["identity"], report_language=lang), "draft-" + lang))
        raw = base64.b64decode(draft["pdf_base64"], validate=True)
        assert sha256(raw).hexdigest() == draft["pdf_sha256"]
        seals[lang] = {"sha256": draft["pdf_sha256"], "size": len(raw)}
    assert seals["en"] != seals["es-MX"]
    expected = {lang: SealedPdf(v["sha256"], v["size"]) for lang, v in seals.items()}
    issuer = dict(record=record, recipient=principal, policy=policy)
    missing = "^ordinary_final_seven_controls_required$"
    with pytest.raises(ValueError, match=missing):
        require_final_seven_controls(record)
    with pytest.raises(ValueError, match=missing):
        reports.prepared_pair(**issuer)
    with pytest.raises(ValueError, match=missing):
        reports.activate_pair(**issuer, expected=expected)
    _assert_empty(tmp_path)

    async def scenario():
        async with native_issuer_client(app) as client:
            intent = await issuance_intent(client, url, policy, record)
            for operation, payload in (("prepare", intent), ("activate", intent | {"editions": seals})):
                response = await client.post(url + operation, json=payload)
                assert response.status_code == 409 and response.json() == {"reason": "issuance_unavailable"}
                _assert_empty(tmp_path)
                assert_private(reports, bound)

    asyncio.run(scenario())


def assert_pdf(content, seal, locale):
    assert len(content) == seal["size"]
    assert sha256(content).hexdigest() == seal["sha256"]
    label = {"en": "Human reviewed NO", "es-MX": "Revisión humana NO"}[locale]
    text = " ".join(PdfReader(BytesIO(content), strict=True).pages[0].extract_text().split())
    assert label in text


def test_sqlite_cannot_commit_measured_pair_without_transactional_approval(tmp_path, monkeypatch):
    from tests.offline_seven_controls_fixture import scored_review_record

    record = scored_review_record(monkeypatch, tmp_path, automated=True, requester_run_id="comprun_5251" + "e" * 28)
    app, reports, _, url, _, _, principal = _issuer_for_record(tmp_path, monkeypatch, record, automatic=True)
    policy = issuer_policy(tmp_path, monkeypatch, record)
    bound = reports.bound_run(record["identity"]["run_id"], principal)
    require_final_seven_controls(record)

    async def scenario():
        async with native_issuer_client(app) as client:
            intent = await issuance_intent(client, url, policy, record)
            for change in ({"recipient_actor_id": 99}, {"exact_artifact_confirmed": False},
                           {"expected_artifact_identity": {"revision": 0}}):
                assert (await client.post(url + "prepare", json=intent | change)).status_code == 409
            _assert_empty(tmp_path)
            # Render with the actual certificate and score verifiers. Even
            # correct bytes cannot authorize SQLite as a final write store.
            from nico.self_serve_candidate import report_store

            staged = []
            stage = report_store.stage_bilingual

            def observe(cursor, **kwargs):
                stage(cursor, **kwargs)
                staged.append(kwargs["editions"])

            monkeypatch.setattr(report_store, "stage_bilingual", observe)
            response = await client.post(url + "prepare", json=intent)
            assert response.status_code == 409 and response.json() == {"reason": "issuance_unavailable"}
            pair, = staged
            assert {e.locale for e in pair} == {"en", "es-MX"}
            assert len({e.binding.sha256_hex for e in pair}) == 2
            for e in pair:
                assert_pdf(e.content, {"sha256": e.binding.sha256_hex, "size": e.binding.size}, e.locale)
            _assert_empty(tmp_path)
            assert_private(reports, bound)

    asyncio.run(scenario())


def test_requester_store_binding_refuses_uncommissioned_postgres(monkeypatch):
    from scripts.postgres_self_serve_candidate_proof import fixture_report_store

    schema = "nico_1917_proof_" + "a" * 32
    monkeypatch.delenv("NICO_1917_SYNTHETIC_POSTGRES", raising=False)
    monkeypatch.delenv("NICO_TEST_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="opt-in disposable PostgreSQL"):
        fixture_report_store(schema)
    monkeypatch.setenv("NICO_1917_SYNTHETIC_POSTGRES", "1")
    with pytest.raises(RuntimeError, match="opt-in disposable PostgreSQL"):
        fixture_report_store(schema)
