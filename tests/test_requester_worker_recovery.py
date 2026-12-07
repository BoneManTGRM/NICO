"""Run the public requester HTTP contract against separate OS workers sharing disposable SQL.

Every GitHub request goes to MockTransport. The dispatcher records calls and never
executes a stage. The parent owns the browser cookie jar, including when workers die.
"""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict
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
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate import bilingual_seal, oauth_state_store, prefill_store
from nico.self_serve_candidate.download_binding import DownloadUnavailable, Edition, Principal, private_download
from nico.self_serve_candidate.github_oauth_exchange import exchange_github_actor
from nico.self_serve_candidate.github_target import resolve_target
from nico.self_serve_candidate.oauth_state import GithubAppFlow
from nico.self_serve_candidate.oauth_state_store import SqlOAuthStateStore
from nico.self_serve_candidate.issuer_policy import IssuerPolicy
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
from tests.test_self_serve_report_issuance import eligible_requester_package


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


def _start_worker(path, delivery_ready):
    # The spawn start method creates each app, provider client, session map, and
    # process lock from scratch. Only the database is shared between workers.
    global _client, _provider, _now
    _now = 100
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
    def __init__(self, path):
        self.path = path
        self.pools = []
        self.worker = None
        self.lose_response = False

    def start(self, *, delivery_ready=True):
        pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"), initializer=_start_worker,
                                   initargs=(self.path, delivery_ready))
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
    workers = Workers(path)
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


def test_requester_recovers_progress_but_stored_pair_requires_original_observations(workers):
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
        for index, stage in enumerate(COMPREHENSIVE_STAGES):
            result = {"status": "complete"}
            if stage == FINAL_REPORT_STAGE_ID:
                package = eligible_requester_package(record["identity"], "synthetic-transport-" + run_id)
                result.update(report_package=package, assessment=package["json"]["assessment"])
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
        editions = []
        for locale, title in (("en", "Automated report"), ("es-MX", "Informe automatizado")):
            content = sample_pdf(f"{title} | {run_id} | Human reviewed: No")
            seal = SealedPdf(sha256(content).hexdigest(), len(content))
            editions.append(bilingual_seal.RetainedEdition(locale, seal, content))
        reports = RequesterReportStore(connect, dialect=DIALECT)
        issuer = {"record": record, "recipient": Principal("https://github.com", str(OWNER))}
        expected = {e.locale: e.binding for e in editions}
        with pytest.raises(DownloadUnavailable):
            reports.prepare_pair(**issuer, editions=tuple(editions))
        with pytest.raises(DownloadUnavailable):
            reports.activate_pair(**issuer, expected=expected)
        bound = reports.bound_run(run_id, issuer["recipient"])
        policy = IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=bound.actor_id,
                             app_id=bound.scope.app_id, installation_id=bound.scope.installation_id,
                             repository_id=bound.scope.repository_id, commit_sha=bound.commit)
        # Represent a historical database row explicitly. Creating it through
        # today's store would test a new issuance instead of pre-upgrade data.
        with closing(connect()) as conn, closing(conn.cursor()) as cur:
            bilingual_seal.stage_bilingual(cur, dialect=DIALECT, run_id=run_id, revision=bound.revision, editions=tuple(editions))
            seals = {lang: {"sha256": seal.sha256_hex, "size": seal.size} for lang, seal in expected.items()}
            cur.execute(_statement("INSERT INTO nico_self_serve_report_grants VALUES (?, ?, 'prepared', ?, ?)"),
                        (run_id, bound.revision, json.dumps({**asdict(bound), "issuer": "nico"}), json.dumps(seals)))
            conn.commit()
        assert reports.prepared_pair(**issuer, policy=policy) == ()
        with pytest.raises(DownloadUnavailable):
            reports.prepare_pair(**issuer, policy=policy, editions=tuple(editions), authorize=lambda: True)
        with pytest.raises(DownloadUnavailable):
            reports.read_prepared(**issuer, policy=policy, locale="en")
        with pytest.raises(DownloadUnavailable):
            reports.activate_pair(**issuer, policy=policy, expected=expected, authorize=lambda: True)
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET state='active' WHERE run_id=?"), (run_id,))
            conn.commit()
        assert run_id in {item["run_id"] for item in reports.candidate_page(policy, None)["runs"]}

        def stored(locale):
            return private_download(bound.principal, Edition(run_id, locale), store=reports.for_authorized_run(bound))

        def retained(locale):
            with closing(connect()) as conn, closing(conn.cursor()) as cur:
                return bilingual_seal.read_edition(cur, dialect=DIALECT, run_id=run_id, revision=bound.revision,
                                                  locale=locale, expected=expected[locale])

        for edition in editions:
            assert retained(edition.locale) == edition.content
            with pytest.raises(DownloadUnavailable):
                stored(edition.locale)
            answer = download(edition.locale)
            assert answer.status_code == 404
            assert "no-store" in answer.headers["cache-control"]
        # A clock or explicit revocation prevents replacement of the old bytes,
        # even though this accepted revision is the one commissioned by the policy.
        with closing(connect()) as conn:
            clocked = {**asdict(bound), "issuer": "nico", "physical_pair_verified_at_utc": "2020-01-01T00:00:00Z"}
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET authority_json=? WHERE run_id=?"),
                         (json.dumps(clocked), run_id))
            conn.commit()
        assert run_id not in {item["run_id"] for item in reports.candidate_page(policy, None)["runs"]}
        with pytest.raises(DownloadUnavailable):
            reports.prepared_pair(**issuer, policy=policy)
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET authority_json=? WHERE run_id=?"),
                         (json.dumps({**asdict(bound), "issuer": "nico"}), run_id))
            conn.commit()
        progress = browser.post("progress", json={"run_id": run_id})
        assert progress.status_code == 200 and progress.json()["available_locales"] == []
        # Independent worker without an OAuth token must never serve from the shared session alone.
        workers.worker = first
        assert download("en").status_code == 401
        assert _recover(browser, "download", run_id, locale="en", code="colleague").status_code in (403, 404)
        workers.worker.submit(_provider_change, advance_clock=86400, head="ef" * 20).result(timeout=45)
        recovered_pdf = _recover(browser, "download", run_id, locale="es-MX")
        assert recovered_pdf.status_code == 404
        assert recovered_pdf.headers["content-type"].startswith("application/json")

        def set_bytes(content):
            with closing(connect()) as conn:
                conn.execute(_statement("UPDATE nico_self_serve_retained_editions SET content=? WHERE run_id=? AND locale='en'"),
                             (content, run_id))
                conn.commit()

        set_bytes(editions[1].content)
        assert retained("en") is None
        with pytest.raises(DownloadUnavailable):
            stored("en")
        assert _recover(browser, "download", run_id, locale="en").status_code in (403, 404)
        set_bytes(editions[0].content)
        assert retained("en") == editions[0].content
        with pytest.raises(DownloadUnavailable):
            stored("en")
        workers.worker.submit(_provider_change, revoked=True).result(timeout=45)
        assert _recover(browser, "download", run_id, locale="en").status_code in (403, 404)
        workers.worker.submit(_provider_change).result(timeout=45)
        # Changing the retained grant's authoritative revision fails closed even
        # when recipient, repository, and bytes still match.
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET revision=revision+1 WHERE run_id=?"), (run_id,))
            conn.commit()
        with pytest.raises(DownloadUnavailable):
            stored("es-MX")
        assert _recover(browser, "download", run_id, locale="es-MX").status_code in (403, 404)
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET revision=revision-1 WHERE run_id=?"), (run_id,))
            conn.commit()
        assert reports.revoke_pair(run_id=run_id, revision=record["revision"])
        with pytest.raises(DownloadUnavailable):
            stored("es-MX")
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
