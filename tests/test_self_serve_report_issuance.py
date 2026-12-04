"""Bandit-only intake denials and private issuance contracts on a commissioned NICO assessment."""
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
from nico.comprehensive_review_decision_v1 import report_package_from_record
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


def isolated_transport_lookup(store):
    from nico.storage import MemoryAdapter

    if type(store) is not MemoryAdapter:
        raise AssertionError("fixture lookup requires an isolated memory store")

    def lookup(scan_id):
        if not scan_id.startswith("synthetic-comprun_"):
            raise AssertionError("fixture scanner identifier required")
        return store.get("scanner_runs", scan_id)

    return lookup


def retain_transport_observation(root, identity, store):
    """A synthetic Bandit capture for isolated transport tests, never a release assessment."""
    import gzip
    from nico.storage import MemoryAdapter

    # Do not write this synthetic capture into a cloud/application database.
    if not isinstance(store, MemoryAdapter):
        raise AssertionError("synthetic transport observations require isolated memory storage")
    raw = b'{"fixture":"NICO synthetic transport observation","results":[],"errors":[]}'
    encoded = gzip.compress(raw, mtime=0)
    root.mkdir(parents=True, exist_ok=True)
    scan_id = "synthetic-" + identity["run_id"]
    key = scan_id + ".json.gz"
    (root / key).write_bytes(encoded)
    artifact = {"storage_key": key, "sha256": sha256(raw).hexdigest(), "gzip_sha256": sha256(encoded).hexdigest(),
                "retained_bytes": len(raw), "gzip_bytes": len(encoded), "redacted": True}
    binding = {k: identity[k] for k in ("run_id", "repository", "customer_id", "project_id", "commit_sha")}
    row = {**binding, "scan_id": scan_id, "scanner_name": "bandit", "status": "completed", "state": "completed",
           "completed": True, "verified": True, "verified_complete": True, "verified_for_this_report": True,
           "current_run": True, "exact_commit_match": True, "execution_observed_for_this_report": True,
           "output_capture_complete": True, "returncode_valid": True, "exit_code": 0, "findings": [],
           "raw_artifact": artifact, "raw_artifact_sha256": artifact["sha256"], "raw_artifact_retention_complete": True}
    store.put("scanner_runs", scan_id, {**binding, "scan_id": scan_id, "status": "complete", "snapshot_match": True,
                                       "actual_commit_sha": identity["commit_sha"], "snapshot_commit_sha": identity["commit_sha"],
                                       "tools_requested": ["bandit"], "scanner_results": [row]})
    # Private storage locators stay in the retained row, outside both report editions.
    return {key: value for key, value in row.items() if key != "raw_artifact"}


def eligible_requester_package(identity, report_id, *, scanner, native=None):
    """Build the ordinary report and its work counts from a clean synthetic scan."""
    language = identity["report_language"]
    document = _package(language)["json"]
    document["report_id"] = report_id
    document["identity"].update(identity)
    document["canonical_findings"] = []
    if native:
        document["repository_evidence"] = {"inventory_paths": native["paths"]}
        document["scanner_execution_records"] = native["scanner_stage"].get("scanner_execution_records", [])
    else:
        if scanner is not None:
            document["identity"]["scan_id"] = scanner["scan_id"]
        document["scanner_execution_records"] = [scanner] if scanner is not None else []
    register = providers.build_canonical_scanner_finding_register(
        {"scanner_results": document["scanner_execution_records"], "snapshot_commit_sha": identity["commit_sha"]}, identity["commit_sha"],
    )
    document["assessment"]["canonical_scanner_finding_register"] = refine_candidate_review_workload(register)
    return rebuild_client_artifacts({"json": document, "report_id": report_id})


def owned_source_stages(identity, *, tree="b" * 40, paths=("owned.py",)):
    from nico.snapshot_execution_inputs import execution_input_manifest

    # Compilation-contract and Comprehensive unit checks supply just their
    # owned commit. Only the requester transport fixture has a provider principal.
    requester = isinstance(identity, dict)
    commit = identity["commit_sha"] if requester else identity
    snapshot = {"status": "attached", "exact_commit_verified": True, "commit_sha": commit, "tree_sha": tree}
    bundle = {}
    if requester:
        scope = {key: identity[key] for key in ("run_id", "repository", "customer_id", "project_id")}
        receipt = {"provider": "github", "instance": "github.com", "visibility": "public",
                   "run_id": identity["run_id"], "repository": identity["repository"], "commit_sha": commit,
                   "tree_sha": tree, "repository_id": int(identity["project_id"].removeprefix("github-repository-"))}
        snapshot.update(scope, provider="github", provider_instance="github.com", requester_source=dict(receipt),
                        access_mode="anonymous_public", credential_used=False, snapshot_id="fixture-snapshot")
        bundle.update(scope, status="attached", repository_provider="github", repository_provider_instance="github.com",
                      provider_access_mode="anonymous_public", provider_credential_used=False,
                      snapshot_id=snapshot["snapshot_id"], snapshot_commit_sha=commit, snapshot_tree_sha=tree,
                      requester_source=dict(receipt))
    profile = {"tree_sha": tree, "tree_collection_succeeded": True, "tree_paths": list(paths)}
    bundle["execution_input_manifest"] = execution_input_manifest(profile, snapshot)
    return {
        "immutable_repository_snapshot": {"snapshot": snapshot},
        "repository_and_delivery_evidence": {"repository_evidence": bundle},
    }


def eligible_requester_record(identity, report_id, *, scanner, native=None):
    record = create_comprehensive_run_record(authorized=True, **{k: identity[k] for k in (
        "run_id", "repository", "commit_sha", "evidence_ledger_id", "customer_id", "project_id",
        "assessment_depth", "report_language",
    )})
    package = eligible_requester_package(record["identity"], report_id, scanner=scanner, native=native)
    source = owned_source_stages(identity, tree=native["tree"], paths=native["paths"]) if native else owned_source_stages(identity)
    for stage in COMPREHENSIVE_STAGES:
        result = {"status": "complete", **source.get(stage, {})}
        if stage == "dependency_security_static_analysis":
            scanner_stage = native["scanner_stage"] if native else {"scan_id": scanner["scan_id"], "scanner_execution_records": [scanner]}
            result.update(scanner_stage)
        if stage == FINAL_REPORT_STAGE_ID:
            result.update(report_package=package, assessment=package["json"]["assessment"])
        record = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
    return record


def ordinary_delivery_evidence_complete(record):
    """Run the delivery verifier against this assessment and its retained scanner store."""
    from nico.self_serve_candidate.analyzer_evidence import analyzers_allow_issuance

    return analyzers_allow_issuance(record, report_package_from_record(record)["json"])


INCOMPLETE_PARENT = "Positive delivery requires the accepted checkout and all nine retained parent observations for this run."


def _bandit_issuer_record(tmp_path, monkeypatch, *, commit=None, language=None):
    run_id = "comprun_5251" + "e" * 28
    record = _review_ready_record()
    identity = record["identity"]
    identity.update(run_id=run_id, customer_id="github-user-12", project_id="github-repository-78")
    if commit is not None:
        identity["commit_sha"] = commit
    if language is not None:
        identity["report_language"] = language
    from nico import comprehensive_scanner_inventory_v1 as inventory
    from nico.self_serve_candidate import analyzer_evidence
    from nico.storage import MemoryAdapter
    fixture_store = MemoryAdapter()
    root = tmp_path / "scanner-capture"
    monkeypatch.setattr(analyzer_evidence, "STORE", fixture_store)
    monkeypatch.setattr(analyzer_evidence, "_retained_scan", isolated_transport_lookup(fixture_store))
    monkeypatch.setattr(inventory, "DEFAULT_RAW_ROOT", root)
    scanner = retain_transport_observation(root, identity, fixture_store)
    record = eligible_requester_record(identity, "synthetic-requester-edition", scanner=scanner)

    reservation = {"run_id": run_id, "provider": "github", "repository": identity["repository"],
                   "project_id": identity["project_id"], "customer_id": identity["customer_id"],
                   "requester_binding": {"actor_id": 12, "app_id": 56, "installation_id": 34,
                                         "repository_id": 78, "source_commit": identity["commit_sha"],
                                         "request_sha256": "sha256:" + "a" * 64}}
    return record, reservation


def issuer_fixture(tmp_path, monkeypatch, *, automatic=False, owned=None, commit=None, language=None):
    if owned is None:
        record, reservation = _bandit_issuer_record(tmp_path, monkeypatch, commit=commit, language=language)
    else:
        assert commit is None and language is None, "Do not override a retained assessment"
        record, reservation = owned.record, owned.reservation["payload"]
    identity = record["identity"]
    run_id = identity["run_id"]
    actor = reservation["requester_binding"]["actor_id"]

    def connect():
        return sqlite3.connect(tmp_path / "issuance.sqlite")

    storage = ComprehensiveRunStore(connect, dialect="sqlite")
    storage.ensure_schema()
    with connect() as db:
        db.execute(SQLITE_SCHEMA)
        db.execute(GRANT_SCHEMA)
    service = ComprehensiveRunService(storage, {})
    if owned is None:
        storage.create(record)
        lease = service.reserve_public_intake(run_id=run_id, request_sha256=ordinary._public_intake_request_sha256(reservation),
                                              payload=reservation)
        assert service.complete_public_intake(run_id=run_id, lease_id=lease["lease_id"], commit_sha=identity["commit_sha"])
    else:
        owned.copy_to(tmp_path / "issuance.sqlite")
    reports = RequesterReportStore(connect, dialect="sqlite")
    app = FastAPI()
    app.state.comprehensive_api_controller = ComprehensiveApiController(service)
    import httpx
    from time import monotonic
    from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA, SqlRequesterPrefill
    from nico.self_serve_candidate.provider_download import VerifiedSession
    from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
    from nico.self_serve_candidate.requester_reports import RequesterReports
    from tests.test_self_serve_requester_handoff import SyntheticGitHub

    with connect() as db:
        db.execute(PREFILL_SCHEMA)
    provider = SyntheticGitHub(**owned.provider_scope()) if owned is not None else SyntheticGitHub()
    sessions = SqlRequesterPrefill(connect, dialect="sqlite", clock=monotonic)
    handoff = OrdinaryRequesterHandoff(
        resolve_target=None, accept=None, clock=monotonic, key=b"owned fixture only".ljust(32, b"0"),
        store=sessions, reports=RequesterReports(
            reports, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(provider))),
    )

    def resume():
        handoff._issue(VerifiedSession(actor, provider.tokens[actor]),
                       {"run_id": run_id, "accepted": True, "locale": "en"}, "/en")

    resume()
    app.state.synthetic_issuer_provider = provider
    app.state.synthetic_issuer_handoff = handoff
    app.state.synthetic_issuer_resume = resume
    app.include_router(report_issuance.requester_issuance_router(
        reports, automatic=automatic, authorize_requester=handoff.can_issue_reports))
    url = "/internal/requester-reports/" + run_id + "/"
    sara, generic = token_urlsafe(24), token_urlsafe(24)
    monkeypatch.setenv("NICO_SARA_OPERATOR_PASSWORD", sara)
    monkeypatch.setenv("NICO_COMPREHENSIVE_OPERATOR_PASSWORD", generic)
    principal = Principal("https://github.com", str(actor))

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


def test_bandit_only_prepare_denies_both_editions(tmp_path, monkeypatch):
    _check_private_issuance(tmp_path, monkeypatch, owned=None)



def _enable_issuer(tmp_path, monkeypatch, record, *, bound=None):
    policy = {"policy": "ordinary-zero-review-en-es-MX-v1", "recipient_actor_id": 12,
              "app_id": 56, "installation_id": 34, "repository_id": 78, "commit_sha": record["identity"]["commit_sha"]}
    if bound is not None:
        policy.update(recipient_actor_id=bound.actor_id, app_id=bound.scope.app_id,
                      installation_id=bound.scope.installation_id, repository_id=bound.scope.repository_id,
                      commit_sha=bound.commit)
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


def test_bandit_only_requester_cannot_prepare_or_activate(tmp_path, monkeypatch):
    _check_private_issuance(tmp_path, monkeypatch, owned=None)


def _check_private_issuance(tmp_path, monkeypatch, *, owned):
    """Positive mode requires a separately commissioned, complete retained assessment."""
    app, reports, record, url, _, _, principal = issuer_fixture(tmp_path, monkeypatch, automatic=True, owned=owned)
    for name in ("NICO_SARA_OPERATOR_PASSWORD", "NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "NICO_ADMIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run_id = record["identity"]["run_id"]
    bound = reports.bound_run(run_id, principal)
    actor = bound.actor_id
    policy = _enable_issuer(tmp_path, monkeypatch, record, bound=bound)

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
            provider.revoked.add(actor)
            assert (await client.post(url + "prepare", json=intent)).status_code == 409
            assert not reports.prepared_pair(record=record, recipient=principal)
            provider.revoked.clear()
            prepared = await client.post(url + "prepare", json=intent)
            if owned is None:
                assert not ordinary_delivery_evidence_complete(record)
                assert prepared.status_code == 409
                assert not reports.prepared_pair(record=record, recipient=principal)
                assert not reports.available_locales(reports.bound_run(run_id, principal))
                return
            assert ordinary_delivery_evidence_complete(record), INCOMPLETE_PARENT
            assert prepared.status_code == 200, prepared.text
            seals = prepared.json()["editions"]
            assert set(seals) == {"en", "es-MX"}
            assert not reports.available_locales(bound)
            provider.admin = False
            assert (await client.post(url + "read-en", json=intent)).status_code == 409
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            provider.admin = True
            handoff = app.state.synthetic_issuer_handoff
            handoff._revoke(handoff.native_session_key(run_id, actor))
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            assert not reports.available_locales(bound)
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



def test_single_bandit_capture_binds_bytes_but_cannot_authorize_delivery(tmp_path, monkeypatch):
    from copy import deepcopy
    from nico.comprehensive_scanner_inventory_v1 import _scanner_metadata
    from nico.self_serve_candidate import analyzer_evidence

    _, _, record, _, _, _, _ = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    canonical = report_package_from_record(record)["json"]
    identity = record["identity"]
    scan_id = record["stage_results"]["dependency_security_static_analysis"]["scan_id"]
    store = analyzer_evidence.STORE
    scan = store.get("scanner_runs", scan_id)
    raw, = scan["scanner_results"]
    assert scan["tools_requested"] == [raw["scanner_name"]] == ["bandit"]
    observed = _scanner_metadata(raw, scan=scan, commit=identity["commit_sha"])
    assert observed["source_identity_verified"] and observed["execution_observed"]
    assert observed["raw_artifact"]["availability"] == "verified"
    bandit, = (row for row in canonical["scanner_execution_records"] if row["scanner_name"] == "bandit")
    assert bandit["scan_id"] == scan_id and bandit["run_id"] == identity["run_id"]
    assert observed["raw_artifact"]["sha256"] == bandit["raw_artifact_sha256"]
    assert analyzer_evidence._succeeded(raw, verified_capture=True)
    assert not analyzer_evidence.analyzers_allow_issuance(record, canonical)

    for update in ({"run_id": "different-run"}, {"actual_commit_sha": "0" * 40},
                   {"tools_requested": ["bandit", "semgrep"]}, {"timed_out_tools": ["bandit"]}):
        changed = {**scan, **update}
        store.put("scanner_runs", scan_id, changed)
        if "run_id" in update or "actual_commit_sha" in update:
            assert not _scanner_metadata(raw, scan=changed, commit=changed["actual_commit_sha"])["source_identity_verified"]
        assert not analyzer_evidence.analyzers_allow_issuance(record, canonical)
    for update in ({"status": "skipped"}, {"state": "failed"}, {"verified_for_this_report": False},
                   {"output_truncated": True}, {"returncode_valid": False}, {"timed_out": True},
                   {"execution_observed_for_this_report": False}, {"status": "not_applicable", "applicable": False}):
        changed = deepcopy(scan)
        changed["scanner_results"][0].update(update)
        store.put("scanner_runs", scan_id, changed)
        assert not analyzer_evidence._succeeded(changed["scanner_results"][0], verified_capture=True)
        assert not analyzer_evidence.analyzers_allow_issuance(record, canonical)
    store.put("scanner_runs", scan_id, scan)
    (tmp_path / "scanner-capture" / (scan_id + ".json.gz")).unlink()
    assert _scanner_metadata(raw, scan=scan, commit=identity["commit_sha"])["raw_artifact"]["availability"] != "verified"
    assert not analyzer_evidence.analyzers_allow_issuance(record, canonical)


def test_volatile_scanner_storage_cannot_authorize_private_issuance(monkeypatch):
    from types import SimpleNamespace
    from nico.self_serve_candidate import analyzer_evidence

    def unexpected_read(*args):
        raise AssertionError("volatile scanner receipts cannot establish retained evidence")

    monkeypatch.setattr(analyzer_evidence, "STORE", SimpleNamespace(persistence_available=False, get=unexpected_read))
    assert analyzer_evidence._retained_scan("scanner-run") is None


def test_ordinary_scope_requires_retained_non_native_inventory(tmp_path, monkeypatch):
    from copy import deepcopy
    from nico.self_serve_candidate.analyzer_evidence import analyzers_allow_issuance

    _, _, record, *rest = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    canonical = report_package_from_record(record)["json"]
    from nico.self_serve_candidate.source_scope import ordinary_source_verified

    assert ordinary_source_verified(record, canonical)
    stages = record["stage_results"]
    for paths in (("only.c",), ("only.cpp",), ("a.c", "b.hpp"), ("CMakeLists.txt",)):
        changed = deepcopy(record)
        changed["stage_results"].update(owned_source_stages(record["identity"], paths=paths))
        assert not ordinary_source_verified(changed, canonical)
        assert not analyzers_allow_issuance(changed, canonical)
    scope = stages["repository_and_delivery_evidence"]["repository_evidence"]
    scope["execution_input_manifest"]["inventory_paths"] = []
    assert not ordinary_source_verified(record, canonical)
    assert not analyzers_allow_issuance(record, canonical)
    del scope["execution_input_manifest"]
    assert not ordinary_source_verified(record, canonical)
    assert not analyzers_allow_issuance(record, canonical)


def test_requester_report_requires_two_observed_public_repository_ids(tmp_path, monkeypatch):
    from copy import deepcopy
    from nico.self_serve_candidate.analyzer_evidence import analyzers_allow_issuance

    _, _, record, *rest = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    canonical = report_package_from_record(record)["json"]
    from nico.self_serve_candidate.github_source_identity import source_verified

    assert source_verified(record)
    for field, value in (("repository_id", 999), ("visibility", "private"), ("commit_sha", "wrong")):
        changed = deepcopy(record)
        receipt = changed["stage_results"]["repository_and_delivery_evidence"]["repository_evidence"]["requester_source"]
        receipt[field] = value
        assert not source_verified(changed)
        assert not analyzers_allow_issuance(changed, canonical)
    del record["stage_results"]["immutable_repository_snapshot"]["snapshot"]["requester_source"]
    assert not analyzers_allow_issuance(record, canonical)


def test_requester_source_checks_numeric_public_identity_before_git_or_commit(monkeypatch):
    from nico import repository_snapshot
    from nico.self_serve_candidate import github_source_identity

    requested = []
    def get(url, **kwargs):
        requested.append(str(url))
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        assert "Authorization" not in kwargs["headers"]
        return github_source_identity.httpx.Response(200, json={"id": 91, "full_name": "owned/repo", "visibility": "public", "private": False})

    monkeypatch.setattr(github_source_identity.httpx, "get", get)
    snapshot = repository_snapshot.resolve_repository_commit({
        "requester_github_repository_id": 78, "repository": "owned/repo",
        "run_id": "owned", "project_id": "github-repository-78", "commit_sha": "a" * 40,
    })
    assert snapshot["resolution_failure_code"] == "requester_github_repository_identity_unverified"
    assert requested == ["https://api.github.com/repositories/78"]
