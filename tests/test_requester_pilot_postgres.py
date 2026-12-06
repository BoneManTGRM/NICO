"""Exercise the private pilot factory on two OS workers in the existing disposable PostgreSQL proof."""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing, contextmanager
from functools import partial
from hashlib import sha256
from io import BytesIO
import json
from multiprocessing import get_context
import os
from secrets import token_hex
from urllib.parse import parse_qs, urlsplit
import time

from fastapi.testclient import TestClient
import httpx
import pytest
from pypdf import PdfReader

from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate import bilingual_seal, oauth_state_store, prefill_store
from nico.self_serve_candidate.pilot_receipt import DISCLOSURES, HEADINGS, MARKER
from nico.self_serve_candidate.report_store import GRANT_SCHEMA
from scripts.postgres_self_serve_candidate_proof import FIXTURE
from scripts.requester_pilot import create_app
import test_requester_worker_recovery as recovery
from test_self_serve_requester_handoff import (
    APP, COLLEAGUE, COMMIT, FORM, INSTALLATION, OWNER, PREFIX, REPOSITORY, SyntheticGitHub,
)

pytestmark = pytest.mark.skipif(
    os.getenv("NICO_1917_SYNTHETIC_POSTGRES") != "1", reason="requires the opt-in disposable PostgreSQL fixture",
)
PILOT = "nico_requester_pilot"
PRIVATE = "/internal/requester-pilot/self-serve"
FRONT = "https://nico.front.test"
BACKEND = "https://nico.back.test"
CALLBACK = BACKEND + PRIVATE + "/railway-callback"
POLICY = {"policy": "ordinary-zero-review-en-es-MX-v1", "recipient_actor_id": OWNER, "app_id": APP,
          "installation_id": INSTALLATION, "repository_id": REPOSITORY, "commit_sha": COMMIT}


@contextmanager
def isolated_database(monkeypatch):
    import psycopg

    if os.getenv("NICO_TEST_DATABASE_URL") != FIXTURE:
        raise RuntimeError("expected the existing disposable loopback PostgreSQL fixture")
    secret = token_hex(24)
    # The existing loopback proof owns this disposable cluster. Only drop objects
    # whose CREATE succeeded in this invocation; never adopt an existing pilot.
    with psycopg.connect(FIXTURE, autocommit=True) as admin:
        admin.execute(psycopg.sql.SQL("CREATE ROLE nico_requester_pilot LOGIN PASSWORD {}").format(
            psycopg.sql.Literal(secret)))
        try:
            admin.execute("CREATE DATABASE nico_requester_pilot")
            try:
                connect = partial(psycopg.connect, FIXTURE, dbname=PILOT,
                                  options="-c search_path=nico_requester_pilot,pg_catalog")
                with connect() as db:
                    db.execute("REVOKE ALL ON DATABASE nico_requester_pilot FROM PUBLIC")
                    db.execute("GRANT CONNECT ON DATABASE nico_requester_pilot TO nico_requester_pilot")
                    db.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
                    db.execute("CREATE SCHEMA nico_requester_pilot")
                    db.execute("GRANT USAGE ON SCHEMA nico_requester_pilot TO nico_requester_pilot")
                    for schema in (oauth_state_store.POSTGRES_SCHEMA, prefill_store.POSTGRES_SCHEMA,
                                   bilingual_seal.POSTGRES_SCHEMA, GRANT_SCHEMA):
                        db.execute(schema)
                ComprehensiveRunStore(connect, dialect="postgres").ensure_schema()
                with connect() as db:
                    db.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "
                               "nico_requester_pilot TO nico_requester_pilot")
                monkeypatch.setenv("NICO_REQUESTER_PILOT_DATABASE_URL",
                                   f"postgresql://nico_requester_pilot:{secret}@127.0.0.1:5432/nico_requester_pilot")
                yield connect
            finally:
                admin.execute("DROP DATABASE nico_requester_pilot")
        finally:
            admin.execute("DROP ROLE nico_requester_pilot")


def _start_pilot():
    # Only the GitHub HTTP transport is simulated. Unrecognized outbound calls
    # are rejected by SyntheticGitHub. Async issuer calls stay inside the real app.
    recovery._provider = SyntheticGitHub(callback=CALLBACK)
    httpx.HTTPTransport.handle_request = lambda _transport, request: recovery._provider(request)
    recovery._client = TestClient(create_app(), base_url=BACKEND, follow_redirects=False)
    recovery._client.__enter__()


def _stop_pilot():
    recovery._client.__exit__(None, None, None)


def _provider(field, value):
    setattr(recovery._provider, field, value)


class PilotWorkers(recovery.Workers):
    def start(self):
        pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"), initializer=_start_pilot)
        self.pools.append(pool)
        return pool

    def transport(self, request, *, worker=None):
        if request.url.host == "nico.back.test":
            assert request.url.path in (PRIVATE + "/railway-start", PRIVATE + "/railway-callback")
            return super().transport(request, worker=worker)
        assert request.url.host == "nico.front.test" and not request.url.query
        assert request.url.path.startswith(PREFIX + "/")
        step = request.url.path[len(PREFIX) + 1:]
        assert step in {"sign-in", "recover", "complete", "accept", "prefill", "progress", "download"}
        headers = httpx.Headers(request.headers)
        headers["Host"] = "nico.back.test"
        headers["X-Nico-Requester-Protocol"] = "direct-return-v1"
        method = "POST" if step == "complete" else request.method
        upstream = httpx.Request(method, BACKEND + PRIVATE + "/direct-v1/" + step,
                                 headers=headers, content=request.content)
        return super().transport(upstream, worker=worker)

    def stop(self, pool):
        self.pools.remove(pool)
        try:
            pool.submit(_stop_pilot).result(timeout=30)
        except BrokenProcessPool:
            pass
        finally:
            pool.shutdown()

    def close(self):
        for pool in self.pools.copy():
            self.stop(pool)


def _complete(browser, start, code="owner"):
    assert start.status_code == 200
    launch = start.json()
    assert launch["protocol"] == "direct-return-v1"
    begin = browser.post(BACKEND + PRIVATE + "/railway-start", data={"launch": launch["launch"]})
    assert begin.status_code == 303
    url = urlsplit(begin.headers["location"])
    assert (url.scheme, url.netloc, url.path) == ("https", "github.com", "/login/oauth/authorize")
    query = parse_qs(url.query)
    assert query["redirect_uri"] == [CALLBACK] and query["code_challenge_method"] == ["S256"]
    state, = query["state"]
    returned = browser.get(CALLBACK, params={"code": code, "state": state})
    assert returned.status_code == 303 and returned.headers["location"] == FRONT + PREFIX + "/complete"
    return browser.get(returned.headers["location"])


def _recover(browser, action, run_id, *, locale=FORM["locale"], code="owner"):
    start = browser.post("recover", json={"action": action, "run_id": run_id, "locale": locale})
    return _complete(browser, start, code)


def wait_for(probe, *, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(0.1)
    pytest.fail("the inert pilot did not reach the expected durable state")


def test_private_pilot_two_workers_with_real_postgres(tmp_path, monkeypatch):
    policy_file = tmp_path / "delegation.json"
    policy_file.write_text(json.dumps(POLICY))
    for key, value in {
        "PILOT_ONLY": "1", "AUTOMATED_ISSUANCE_ENABLED": "1", "PREFILL_ENABLED": "1",
        "PREFILL_RETENTION_VERIFIED": "1", "HANDOFF_ENABLED": "1", "TERMS_REVISION": FORM["terms_shown"],
        "DIRECT_RETURN_ENABLED": "1", "ORIGIN": FRONT, "BACKEND_ORIGIN": BACKEND,
        "GITHUB_CALLBACK": CALLBACK, "GITHUB_APP_ID": str(APP),
        "GITHUB_CLIENT_ID": "fixture_id", "GITHUB_CLIENT_SECRET": "synthetic", "ISSUER_POLICY_FILE": str(policy_file),
    }.items():
        monkeypatch.setenv("NICO_REQUESTER_" + key, value)

    with isolated_database(monkeypatch) as connect, closing(PilotWorkers(None)) as workers:
        with connect() as db:
            db.execute("GRANT TEMP ON DATABASE nico_requester_pilot TO nico_requester_pilot")
        with pytest.raises(RuntimeError, match="requester_pilot_storage_unavailable"):
            create_app()
        with connect() as db:
            db.execute("REVOKE TEMP ON DATABASE nico_requester_pilot FROM nico_requester_pilot")

        workers.worker = first = workers.start()
        first_pid = first.submit(os.getpid).result(timeout=45)
        direct = ("GET", BACKEND + PREFIX + "/prefill", [], b"")
        assert first.submit(recovery._serve, direct).result(timeout=45)[0] == 404
        with httpx.Client(base_url=FRONT + PREFIX + "/", headers={"Origin": FRONT},
                          transport=httpx.MockTransport(workers.transport)) as browser:
            for field, invalid, original in (("repo_id", REPOSITORY + 1, REPOSITORY),
                                             ("installation", INSTALLATION + 1, INSTALLATION),
                                             ("commit", "a" * 40, COMMIT)):
                first.submit(_provider, field, invalid).result(timeout=45)
                assert _complete(browser, browser.post("sign-in", json=FORM)).status_code == 403
                first.submit(_provider, field, original).result(timeout=45)
            assert _complete(browser, browser.post("sign-in", json=FORM), "colleague").status_code == 403
            with connect() as db:
                assert db.execute("SELECT count(*) FROM nico_comprehensive_intake_reservations").fetchone() == (0,)

            assert _complete(browser, browser.post("sign-in", json=FORM)).status_code == 303
            reply = browser.get("prefill")
            assert reply.status_code == 200
            restored = reply.json()
            assert all(restored[key] == value for key, value in FORM.items())
            run_id = restored["request_run_id"]
            workers.lose_response = True
            with pytest.raises(httpx.ReadError):
                browser.post("accept", json=recovery._accept_payload(restored))
            # The first worker may resume/finish asynchronously; use the actual
            # requester progress action, not an internal stage/issuer invocation.
            def terminal_progress():
                response = browser.post("progress", json={"run_id": run_id})
                # A stage may advance between the two integrity-checked reads.
                if response.status_code == 503:
                    assert response.json() == {"reason": "requester_read_unavailable"}
                    return False
                assert response.status_code == 200, response.text
                return response.json()["completed_stages"] == response.json()["total_stages"]
            wait_for(terminal_progress)
            workers.stop(first)
            workers.worker = second = workers.start()
            assert second.submit(os.getpid).result(timeout=45) != first_pid
            assert browser.post("progress", json={"run_id": run_id}).status_code == 401
            assert _recover(browser, "resume", run_id, code="colleague").status_code == 404
            assert _recover(browser, "resume", run_id).status_code == 303
            assert browser.get("prefill").json()["run_id"] == run_id

            def active():
                with connect() as db:
                    return db.execute("SELECT state FROM nico_self_serve_report_grants WHERE run_id=%s",
                                      (run_id,)).fetchall() == [("active",)]
            wait_for(active)
            progress = browser.post("progress", json={"run_id": run_id})
            assert progress.status_code == 200
            assert set(progress.json()["available_locales"]) == {"en", "es-MX"}
            assert progress.json()["status"] == "completed"
            with connect() as db:
                grants = db.execute("SELECT locale, digest, content FROM nico_self_serve_retained_editions "
                                    "WHERE run_id=%s", (run_id,)).fetchall()
                assert db.execute("SELECT run_id, attempt_count FROM nico_comprehensive_intake_reservations"
                                  ).fetchall() == [(run_id, 1)]
                assert db.execute("SELECT run_id FROM nico_comprehensive_runs").fetchall() == [(run_id,)]
            record = ComprehensiveRunStore(connect, dialect="postgres").load(run_id)
            assert record["terminal"] and all(step[MARKER] is True for step in record["stage_results"].values())
            assert {r[0] for r in grants} == {"en", "es-MX"}
            for language, digest, content in grants:
                response = _recover(browser, "download", run_id, locale=language)
                assert response.status_code == 200
                assert response.content == bytes(content) and sha256(response.content).hexdigest() == digest
                assert response.headers["content-language"] == language and "no-store" in response.headers["cache-control"]
                page, = PdfReader(BytesIO(response.content)).pages
                cover = page.extract_text()
                assert HEADINGS[language] in cover and DISCLOSURES[language] in cover
                assert run_id in cover and COMMIT in cover and FORM["repository"] in cover
            assert _recover(browser, "download", run_id, code="colleague").status_code == 404
            second.submit(_provider, "revoked", {OWNER}).result(timeout=45)
            assert _recover(browser, "download", run_id).status_code in (403, 404)
            second.submit(_provider, "revoked", set()).result(timeout=45)
            policy_file.write_text(json.dumps(POLICY | {"recipient_actor_id": COLLEAGUE}))
            assert _recover(browser, "download", run_id).status_code in (403, 404)
