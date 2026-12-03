"""Run the public requester HTTP contract against separate OS workers sharing disposable SQL.

Every GitHub request goes to MockTransport. The dispatcher records calls and never
executes a stage. The parent owns the browser cookie jar, including when workers die.
"""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from functools import partial
from hashlib import sha256
from multiprocessing import get_context
import json
import os
from uuid import uuid4
import sqlite3
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from nico import comprehensive_api_routes as ordinary
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
from nico.comprehensive_run_record import apply_comprehensive_stage_result
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate import bilingual_seal, oauth_state_store, prefill_store
from nico.self_serve_candidate.download_binding import Principal
from nico.self_serve_candidate.github_oauth_exchange import exchange_github_actor
from nico.self_serve_candidate.github_target import resolve_target
from nico.self_serve_candidate.oauth_state import GithubAppFlow
from nico.self_serve_candidate.oauth_state_store import SqlOAuthStateStore
from nico.self_serve_candidate.ordinary_intake import accept_ordinary_request
from nico.self_serve_candidate.prefill_browser_receipt import PrefillBrowserReceipts
from nico.self_serve_candidate.prefill_http import PrefillDependencies
from nico.self_serve_candidate.prefill_session import compose_requester_prefill
from nico.self_serve_candidate.prefill_store import SqlRequesterPrefill
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.requester_reports import RequesterReports
from nico.self_serve_candidate.sealed_readback import SealedPdf
from test_self_serve_requester_handoff import (
    APP, CALLBACK, FORM, ORIGIN, OWNER, PREFIX, SyntheticGitHub, sample_pdf,
)


POSTGRES = os.getenv("NICO_1917_SYNTHETIC_POSTGRES") == "1"
DIALECT = "postgres" if POSTGRES else "sqlite"


def _connect(path):
    if POSTGRES:
        from scripts.postgres_self_serve_candidate_proof import FIXTURE, connect
        if os.getenv("NICO_TEST_DATABASE_URL") != FIXTURE:
            raise ValueError("PostgreSQL proof requires the existing disposable loopback fixture")
        return connect(path)
    return sqlite3.connect(path, timeout=10)


def _statement(sql):
    return sql.replace("?", "%s") if POSTGRES else sql


class _RetainedFixtureScan:
    """Read the transport observation from the same disposable SQL as the two test workers."""
    def __init__(self, path):
        self.path = path

    def __call__(self, scan_id):
        assert scan_id.startswith("synthetic-comprun_")
        with closing(_connect(self.path)) as connection:
            row = connection.execute(_statement("SELECT payload FROM fixture_scans WHERE id=?"), (scan_id,)).fetchone()
        return json.loads(row[0]) if row else None


def _start_worker(path, delivery_ready, raw_root):
    # The spawn start method creates each app, provider client, session map, and
    # process lock from scratch. Only the database is shared between workers.
    global _client, _provider, _now
    _now = 100
    from nico import comprehensive_scanner_inventory_v1 as inventory
    from nico.self_serve_candidate import analyzer_evidence
    analyzer_evidence._retained_scan = _RetainedFixtureScan(path)
    inventory.DEFAULT_RAW_ROOT = raw_root
    _provider = SyntheticGitHub()

    connect = partial(_connect, path)

    def provider_client():
        return httpx.Client(transport=httpx.MockTransport(_provider))

    def exchange(code, pending):
        with provider_client() as client:
            return exchange_github_actor(client, client_id="fixture_id", client_secret="fixture",
                                         code=code, pending=pending, configured_redirect=CALLBACK)

    def resolve(session, intake, *, pinned_commit=None):
        with provider_client() as client:
            return resolve_target(client, session, app_id=APP, repository=intake.repository, pinned_commit=pinned_commit)

    def inert_dispatch(_controller, *, run_id, payload):
        with closing(connect()) as conn:
            conn.execute(_statement("INSERT INTO fixture_dispatch VALUES (?)"), (run_id,))
            conn.commit()
        return {"run_id": run_id, "status": "dispatched"}

    def no_network(*args, **kwargs):
        raise AssertionError("source acquisition is outside the synthetic proof")

    ordinary.capture_repository_snapshot = no_network
    ordinary.dispatch_browser_continuation = inert_dispatch
    controller = ComprehensiveApiController(ComprehensiveRunService(ComprehensiveRunStore(connect, dialect=DIALECT), {}))
    app = FastAPI()
    ordinary.register_comprehensive_api_routes(app, controller=controller)
    prefill = SqlRequesterPrefill(connect, dialect=DIALECT, clock=lambda: _now)
    reports = RequesterReports(RequesterReportStore(connect, dialect=DIALECT), client_factory=provider_client, delivery_ready=delivery_ready)
    handoff = OrdinaryRequesterHandoff(
        resolve_target=resolve, accept=accept_ordinary_request, store=prefill, clock=lambda: _now,
        key=b"independent synthetic requester proof", reports=reports,
    )
    flow = GithubAppFlow(SqlOAuthStateStore(connect, dialect=DIALECT), configured_redirect=CALLBACK, clock=lambda: _now)
    deps = PrefillDependencies(ORIGIN, "fixture_id", flow, lambda: FORM["terms_shown"], exchange, no_network)
    app.include_router(compose_requester_prefill(deps, sessions=PrefillBrowserReceipts(prefill), store=prefill, handoff=handoff))
    app.include_router(reports.router(handoff, browser_origin=ORIGIN))
    _client = TestClient(app, base_url=ORIGIN, follow_redirects=False)


def _serve(request):
    method, url, headers, body = request
    _client.cookies.clear()
    response = _client.request(method, url, headers=headers, content=body)
    return response.status_code, response.headers.raw, response.content


def _provider_change(*, advance_clock=0, head=None, revoked=False):
    global _now
    _now += advance_clock
    if head is not None:
        _provider.commit = head
    _provider.revoked = {OWNER} if revoked else set()


class Workers:
    def __init__(self, path, raw_root):
        self.path = path
        self.raw_root = raw_root
        self.pools = []
        self.worker = None
        self.lose_response = False

    def start(self, *, delivery_ready=True):
        pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"), initializer=_start_worker,
                                   initargs=(self.path, delivery_ready, self.raw_root))
        self.pools.append(pool)
        return pool

    def transport(self, request, *, worker=None):
        status, headers, content = (worker or self.worker).submit(
            _serve, (request.method, str(request.url), request.headers.raw, request.content),
        ).result(timeout=45)
        if self.lose_response:
            self.lose_response = False
            assert status == 200
            raise httpx.ReadError("fixture dropped the response")
        return httpx.Response(status, headers=headers, content=content)

    def close(self):
        for pool in self.pools:
            pool.shutdown()


@pytest.fixture
def workers(tmp_path):
    path = "requester_proof_" + uuid4().hex if POSTGRES else tmp_path / "ordinary.sqlite"
    workers = Workers(path, tmp_path / "synthetic-scanner-capture")
    try:
        with closing(_connect(path)) as conn:
            if POSTGRES:
                from psycopg import sql
                conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(path)))
                schemas = (oauth_state_store.POSTGRES_SCHEMA, prefill_store.POSTGRES_SCHEMA, bilingual_seal.POSTGRES_SCHEMA)
            else:
                conn.execute("PRAGMA journal_mode=WAL")
                schemas = (oauth_state_store.SQLITE_SCHEMA, prefill_store.SQLITE_SCHEMA, bilingual_seal.SQLITE_SCHEMA)
            for schema in (*schemas, GRANT_SCHEMA):
                conn.execute(schema)
            conn.execute("CREATE TABLE fixture_scans (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            conn.execute("CREATE TABLE fixture_dispatch (run_id TEXT NOT NULL)")
            conn.commit()
        ComprehensiveRunStore(partial(_connect, path), dialect=DIALECT).ensure_schema()
        yield workers
    finally:
        workers.close()
        if POSTGRES:
            with closing(_connect(path)) as conn:
                conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(path)))
                conn.commit()



def _browser(workers, *, worker=None):
    return httpx.Client(base_url=ORIGIN + PREFIX + "/", headers={"Origin": ORIGIN},
                        transport=httpx.MockTransport(partial(workers.transport, worker=worker)))


def _callback(client, started, code="owner"):
    assert started.status_code == 200, started.text
    state = parse_qs(urlsplit(started.json()["authorization_url"]).query)["state"][0]
    return client.get("callback", params={"state": state, "code": code})


def _sign_in(client):
    assert _callback(client, client.post("sign-in", json=FORM)).status_code == 303
    restored = client.get("prefill")
    assert restored.status_code == 200
    assert all(restored.json()[key] == value for key, value in FORM.items())
    return restored.json()


def _accept_payload(restored):
    return {key: restored[key] for key in ("handoff_id", "terms_shown", "locale")}


def _recover(client, action, run_id, *, locale=FORM["locale"], code="owner", **extra):
    start = client.post("recover", json={"action": action, "run_id": run_id, "locale": locale, **extra})
    return _callback(client, start, code)


def _assert_no_persisted_provider_token(path):
    with closing(_connect(path)) as db:
        rows = repr(db.execute("SELECT * FROM nico_self_serve_requester_prefill").fetchall())
        rows += repr(db.execute("SELECT * FROM nico_self_serve_oauth_pending").fetchall())
        rows += repr(db.execute("SELECT * FROM nico_comprehensive_intake_reservations").fetchall())
    assert all(token not in rows for token in SyntheticGitHub().tokens.values())


def _durable_counts(path):
    with closing(_connect(path)) as conn:
        runs = conn.execute("SELECT run_id FROM nico_comprehensive_runs").fetchall()
        attempts = conn.execute("SELECT run_id, attempt_count FROM nico_comprehensive_intake_reservations").fetchall()
        jobs = conn.execute("SELECT run_id FROM fixture_dispatch").fetchall()
    return runs, attempts, jobs


def test_worker_change_then_reauthentication_accepts_the_original_pinned_request(workers):
    first, second = workers.start(), workers.start()
    assert first.submit(os.getpid).result(timeout=45) != second.submit(os.getpid).result(timeout=45)
    workers.worker = first
    with _browser(workers) as browser:
        before = _sign_in(browser)
        locator = before["request_run_id"]
        workers.worker = second
        assert browser.get("prefill").json() == before
        accept = _accept_payload(before)
        assert browser.post("accept", json=accept).status_code == 401
        assert _durable_counts(workers.path) == ([], [], [])
        # Refresh and a second tap race the same consumed OAuth state on independent workers.
        started = browser.post("recover", json={"action": "accept", "run_id": locator, **accept})
        with _browser(workers, worker=first) as duplicate:
            duplicate.cookies.update(browser.cookies)
            assert duplicate.post("accept", json=accept).status_code == 403
            with ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(_callback, browser, started)
                b = pool.submit(_callback, duplicate, started)
                responses = [a.result(), b.result()]
        assert sorted(r.status_code for r in responses) == [303, 403]
        assert _durable_counts(workers.path) == ([(locator,)], [(locator, 1)], [(locator,)])


def test_lost_ack_restart_and_expiry_recover_the_accepted_run_with_a_new_head(workers):
    first = workers.start()
    workers.worker = first
    with _browser(workers) as browser:
        before = _sign_in(browser)
        run_id = before["request_run_id"]
        workers.lose_response = True
        with pytest.raises(httpx.ReadError):
            browser.post("accept", json=_accept_payload(before))
        first.shutdown()
        workers.worker = workers.start()
        workers.worker.submit(_provider_change, advance_clock=86400, head="ef" * 20).result(timeout=45)
        assert _recover(browser, "resume", run_id, code="colleague").status_code == 404
        assert _recover(browser, "resume", run_id).status_code == 303
        receipt = browser.get("prefill").json()
        assert receipt["run_id"] == run_id
        assert receipt["recovered"] is True
        assert _durable_counts(workers.path) == ([(run_id,)], [(run_id, 1)], [(run_id,)])
        _assert_no_persisted_provider_token(workers.path)


def test_requester_reads_progress_and_only_active_exact_bilingual_editions(workers):
    first, second = workers.start(), workers.start()
    workers.worker = first
    with _browser(workers) as browser:
        restored = _sign_in(browser)
        response = browser.post("accept", json=_accept_payload(restored))
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]
        progress = browser.post("progress", json={"run_id": run_id})
        assert progress.status_code == 200, progress.text
        assert progress.json()["completed_stages"] == 0
        assert progress.json()["available_locales"] == []

        connect = partial(_connect, workers.path)

        canonical = ComprehensiveRunStore(connect, dialect=DIALECT)
        record = canonical.load(run_id)
        # Advance only synthetic results through the canonical record's revision checks.
        from nico.storage import MemoryAdapter
        from tests.test_self_serve_report_issuance import (
            INCOMPLETE_PARENT, eligible_requester_package, ordinary_delivery_evidence_complete,
            owned_source_stages, retain_transport_observation,
        )

        fixture_store = MemoryAdapter()
        scanner = retain_transport_observation(workers.raw_root, record["identity"], fixture_store)
        scan_id = scanner["scan_id"]
        with closing(connect()) as conn:
            conn.execute(_statement("INSERT INTO fixture_scans (id,payload) VALUES (?,?)"),
                         (scan_id, json.dumps(fixture_store.get("scanner_runs", scan_id))))
            conn.commit()

        stages = {
            **owned_source_stages(record["identity"]),
            "dependency_security_static_analysis": {"scan_id": scan_id, "scanner_execution_records": [scanner]},
            "final_comprehensive_report_generation": {
                "report_package": eligible_requester_package(record["identity"], "synthetic-recovery-pair", scanner=scanner),
            },
        }
        for index, stage in enumerate(COMPREHENSIVE_STAGES):
            result = {"status": "complete", **stages.get(stage, {})}
            advanced = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
            record = canonical.save(advanced, expected_revision=record["revision"])
            if index == 0:
                progress = browser.post("progress", json={"run_id": run_id})
                assert progress.status_code == 200, progress.text
                assert progress.json()["completed_stages"] == 1
                workers.worker = second
                assert browser.post("progress", json={"run_id": run_id}).status_code == 401
                recovered = _recover(browser, "progress", run_id)
                assert recovered.status_code == 200
                assert recovered.json() == progress.json()
                assert "no-store" in recovered.headers["cache-control"]
                # A later read cannot replay an earlier authorization on another worker.
                first.submit(_provider_change, revoked=True).result(timeout=45)
                workers.worker = first
                assert "progress" not in browser.get("prefill").json()
                assert browser.post("progress", json={"run_id": run_id}).status_code == 401
                first.submit(_provider_change).result(timeout=45)
                workers.worker = second

        def download(locale):
            return browser.post("download", json={"run_id": run_id, "locale": locale})

        assert record["terminal"] is True
        # Use the reader in the worker that owns this test connection and its raw capture directory.
        if not second.submit(ordinary_delivery_evidence_complete, canonical.load(run_id)).result(timeout=45):
            for locale in ("en", "es-MX"):
                assert download(locale).status_code in (403, 404)
            raise AssertionError(INCOMPLETE_PARENT)
        editions = []
        for locale, title in (("en", "Automated report"), ("es-MX", "Informe automatizado")):
            content = sample_pdf(f"{title} | {run_id} | Human reviewed: No")
            seal = SealedPdf(sha256(content).hexdigest(), len(content))
            editions.append(bilingual_seal.RetainedEdition(locale, seal, content))
        reports = RequesterReportStore(connect, dialect=DIALECT)
        issuer = {"record": record, "recipient": Principal("https://github.com", str(OWNER))}
        reports.prepare_pair(**issuer, editions=tuple(editions))
        assert download("en").status_code in (403, 404)
        reports.activate_pair(**issuer, expected={e.locale: e.binding for e in editions})
        for edition in editions:
            answer = download(edition.locale)
            assert answer.status_code == 200, answer.text[:100]
            assert answer.content == edition.content
            assert answer.headers["content-language"] == edition.locale
            assert answer.headers["content-type"] == "application/pdf"
            assert "no-store" in answer.headers["cache-control"]
        # Independent worker without an OAuth token must never serve from the shared session alone.
        workers.worker = first
        assert download("en").status_code == 401
        assert _recover(browser, "download", run_id, locale="en", code="colleague").status_code in (403, 404)
        workers.worker.submit(_provider_change, advance_clock=86400, head="ef" * 20).result(timeout=45)
        recovered_pdf = _recover(browser, "download", run_id, locale="es-MX")
        assert recovered_pdf.status_code == 200
        assert recovered_pdf.content == editions[1].content

        def set_bytes(content):
            with closing(connect()) as conn:
                conn.execute(_statement("UPDATE nico_self_serve_retained_editions SET content=? WHERE run_id=? AND locale='en'"),
                             (content, run_id))
                conn.commit()

        set_bytes(editions[1].content)
        assert _recover(browser, "download", run_id, locale="en").status_code in (403, 404)
        set_bytes(editions[0].content)
        workers.worker.submit(_provider_change, revoked=True).result(timeout=45)
        assert _recover(browser, "download", run_id, locale="en").status_code in (403, 404)
        workers.worker.submit(_provider_change).result(timeout=45)
        # Changing the retained grant's authoritative revision fails closed even
        # when recipient, repository, and bytes still match.
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET revision=revision+1 WHERE run_id=?"), (run_id,))
            conn.commit()
        assert _recover(browser, "download", run_id, locale="es-MX").status_code in (403, 404)
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET revision=revision-1 WHERE run_id=?"), (run_id,))
            conn.commit()
        assert reports.revoke_pair(run_id=run_id, revision=record["revision"])
        assert _recover(browser, "download", run_id, locale="es-MX").status_code in (403, 404)
        assert _durable_counts(workers.path)[:2] == ([(run_id,)], [(run_id, 1)])


def test_legacy_schema_preserves_actor_bound_progress_before_pdf_setup(workers):
    with closing(_connect(workers.path)) as conn:
        conn.execute("DROP TABLE nico_self_serve_retained_editions")
        conn.execute("DROP TABLE nico_self_serve_report_grants")
        conn.commit()
    workers.worker = workers.start(delivery_ready=False)
    with _browser(workers) as browser:
        before = _sign_in(browser)
        run_id = browser.post("accept", json=_accept_payload(before)).json()["run_id"]
        workers.worker = workers.start(delivery_ready=False)
        assert _recover(browser, "resume", run_id, code="colleague").status_code == 404
        assert _recover(browser, "resume", run_id).status_code == 303
        progress = browser.post("progress", json={"run_id": run_id})
        assert progress.status_code == 200
        assert progress.json()["run_id"] == run_id
        assert progress.json()["available_locales"] == []
        pending = browser.post("download", json={"run_id": run_id, "locale": "en"})
        assert pending.status_code == 503
        assert pending.json()["reason"] == "requester_report_storage_unavailable"


@pytest.mark.skipif(not POSTGRES, reason="requires the existing disposable PostgreSQL proof")
def test_scanner_queue_ack_loss_claims_one_execution_for_the_same_scope(workers):
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb

    from nico.self_serve_candidate import scanner_dispatch as dispatch
    from nico.storage import POSTGRES_SCHEMA, PostgresAdapter

    class OwnedAdapter(PostgresAdapter):
        def __init__(self):
            self._jsonb = Jsonb

        def _connect(self):
            connection = _connect(workers.path)
            connection.row_factory = dict_row
            return connection

    adapter = OwnedAdapter()
    with adapter._connect() as database:
        database.execute(POSTGRES_SCHEMA)

    from tests.test_self_serve_report_issuance import owned_source_stages

    request_hash = "sha256:" + "7" * 64
    initial = dict(run_id="comprun_5251" + "0" * 28, repository="owned/fixture",
                   customer_id="github-user-12", project_id="github-repository-78", snapshot_id="fixture-snapshot", snapshot_commit_sha="8" * 40,
                   provider_access_mode="anonymous_public", provider_credential_used=False,
                   authorized_by="owner", authorization_scope="owned fixture", tools_requested=["nico-static"],
                   status="queued")
    stages = owned_source_stages({**initial, "commit_sha": initial["snapshot_commit_sha"]})
    initial["requester_source"] = stages["immutable_repository_snapshot"]["snapshot"]["requester_source"]
    pending = dispatch.reserve(adapter, initial, request_hash)
    assert dispatch.reserve(adapter, initial, request_hash) == pending
    assert pending["requester_execution"] == "pending"
    seen = []

    def record(scan, _, *, execution_record):
        assert execution_record["requester_execution"] == "started"
        seen.append((scan, execution_record["requester_execution_started_at"]))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: dispatch.start_pending(adapter, pending, {}, record), range(8)))
    started = dispatch.reserve(adapter, initial, request_hash)
    assert seen == [(started["scan_id"], started["requester_execution_started_at"])]
    assert started["status"] == "running"
    with pytest.raises(ValueError, match="binding_mismatch"):
        dispatch.reserve(adapter, {**initial, "repository": "changed/source"}, request_hash)
    with pytest.raises(ValueError, match="reconciliation_required"):
        dispatch.reserve(adapter, initial, "sha256:" + "9" * 64)


@pytest.mark.parametrize("other_run,expected", [(False, "running"), (True, "blocked")])
def test_scanner_recovery_keeps_only_the_bound_requester_assessment_pending(monkeypatch, other_run, expected):
    from nico import comprehensive_native_providers as native
    from nico.self_serve_candidate.scanner_dispatch import scan_id

    reservation = "sha256:" + "a" * 64
    identifier = scan_id(reservation)
    from tests.test_self_serve_report_issuance import owned_source_stages

    source = dict(run_id="run-original", customer_id="github-user-12", project_id="github-repository-78", repository="owned/repo")
    commit = "b" * 40
    stages = owned_source_stages({**source, "commit_sha": commit})
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    snapshot["provider_access_observed"] = True
    stages["dependency_security_static_analysis"] = {"scan_id": identifier}
    context = dict(**source, commit_sha=commit, evidence_ledger_id="ledger", requester_scan_reservation=reservation,
                   requester_github_repository_id=snapshot["requester_source"]["repository_id"], prior_stage_results=stages)
    scan = dict(**source, scan_id=identifier, status="recovery_required", snapshot_commit_sha=commit,
                snapshot_id=snapshot["snapshot_id"], requester_source=snapshot["requester_source"])
    if other_run:
        scan["run_id"] = "another-run"
    monkeypatch.setattr(native, "start_snapshot_scan", lambda *args, **kwargs: scan)
    result = native.scanner_suite_provider(context)
    assert result["status"] == expected
    assert result["client_delivery_allowed"] is False
