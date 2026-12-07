"""Loopback WebKit coverage of ordinary denial and explicitly marked private test receipts."""
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from io import BytesIO
from http import HTTPStatus
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_bytes
from select import select
import json
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI
import httpx
from pypdf import PdfReader
import uvicorn

from nico.self_serve_candidate import runtime_mount
from nico.self_serve_candidate.requester_reports import RequesterReports
from nico.self_serve_candidate.github_target import resolve_target
from nico.self_serve_candidate.github_oauth_exchange import exchange_github_actor
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA as STATE_SCHEMA
from nico.self_serve_candidate.pilot_receipt import DISCLOSURES, HEADINGS
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.run_identity import is_canonical_run_id
from tests.test_self_serve_requester_handoff import (
    APP, COLLEAGUE, COMMIT, FORM, INSTALLATION, OWNER, REPOSITORY, SyntheticGitHub,
)

_ORIGIN = "https://nico.front.test"
_BACKEND = "https://nico.back.test"
_TEST_RECEIPTS = os.getenv("NICO_REQUESTER_PILOT_ONLY") == "1"
_BACKEND_PREFIX = "/internal/requester-pilot/self-serve" if _TEST_RECEIPTS else "/requester/self-serve"
_START = _BACKEND_PREFIX + "/railway-start"
_CALLBACK = _BACKEND_PREFIX + "/railway-callback"
_COMPLETE = "/requester/self-serve/complete"
_COMPLETION_COOKIE = "__Host-nico_requester_completion"
_OAUTH_COOKIE = "__Host-nico_requester_oauth"
_PROVIDER = "https://github.com/login/oauth/authorize?"
_PREFILL = "/requester/self-serve/prefill"
_ACCEPT = "/requester/self-serve/accept"
# The Next relay has a 15 s upstream deadline. The synthetic CONNECT tunnel
# and observer must let that bounded HTTP result reach the test first.
_FIXTURE_TUNNEL_IDLE_SECONDS = 20
_RELAY_RESPONSE_TIMEOUT_MS = 20_000


_FRONT = r"""
const {createServer} = require('node:https');
const {readFileSync} = require('node:fs');
const Socket = require('node:net').Socket;
const next = require('next');
const [front, back, cert, key] = process.argv.slice(1);
const connect = Socket.prototype.connect;
Socket.prototype.connect = function (...args) {
  let o = args[0];
  if (Array.isArray(o)) o = o[0];
  if (typeof o !== 'object' || o.host !== 'nico.back.test' || String(o.port) !== '443')
    throw new Error('non-fixture connection rejected');
  // Preserve TLS hostname verification and the public Host field while
  // connecting exclusively to the local backend.
  o.host = '127.0.0.1';
  o.port = Number(back);
  return connect.apply(this, args);
};
const application = next({dev:false, hostname:'nico.front.test', port:443, customServer:true});
application.prepare().then(() => {
  const handler = application.getRequestHandler();
  createServer({key:readFileSync(key), cert:readFileSync(cert)}, (req, res) => {
    if (req.headers.host !== 'nico.front.test') { res.writeHead(400); res.end(); return; }
    if (process.env.NICO_REQUESTER_PILOT_ONLY === '1' && req.url.startsWith('/requester/pilot-assets/_next/static/'))
      req.url = req.url.slice('/requester/pilot-assets'.length);
    return handler(req, res);
  }).listen(Number(front), '127.0.0.1');
}).catch(() => { process.exitCode=1; });
"""


def _receipt_name(commissioned):
    return "__Host-nico_requester_session" if commissioned else "__Host-nico_requester_prefill"


def _backend(directory, port):
    db = directory / "synthetic.sqlite"
    with closing(sqlite3.connect(db)) as cn:
        # The real dispatcher writes while the accepted requester reads its
        # receipt. Use the same SQLite journal as the multiworker recovery proof.
        journal = cn.execute("PRAGMA journal_mode=WAL").fetchone()
        assert journal == ("wal",), "fixture_concurrent_reader_journal_unavailable"
        cn.execute(STATE_SCHEMA)
        cn.execute(PREFILL_SCHEMA)
        cn.commit()

    class Cursor(sqlite3.Cursor):
        def execute(self, statement, bindings=()):
            return super().execute(statement.replace("%s", "?"), bindings)

    class Connection(sqlite3.Connection):
        def cursor(self):
            return super().cursor(factory=Cursor)

    def connect():
        return sqlite3.connect(db, factory=Connection)

    from nico import comprehensive_api_routes as ordinary
    from nico.comprehensive_api_controller import ComprehensiveApiController
    from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
    from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result
    from nico.comprehensive_run_service import ComprehensiveRunService
    from nico.comprehensive_run_store import ComprehensiveRunStore
    from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA as EDITIONS
    from nico.self_serve_candidate.ordinary_intake import accept_ordinary_request
    from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore

    github = SyntheticGitHub(callback=_BACKEND + _CALLBACK)

    def provider_client():
        github.commit = (directory / "simulated-github-head").read_text(encoding="ascii")
        github.commit_objects[github.commit] = {"__typename": "Commit", "oid": github.commit}
        return httpx.Client(transport=httpx.MockTransport(github))

    def exchange(client_id, secret, redirect, code, pending):
        with provider_client() as client:
            return exchange_github_actor(client, client_id=client_id, client_secret=secret,
                                         code=code, pending=pending, configured_redirect=redirect)

    def target(session, intake, *, pinned_commit=None):
        with provider_client() as client:
            return resolve_target(client, session, app_id=APP, repository=intake.repository, pinned_commit=pinned_commit)

    storage = ComprehensiveRunStore(connect, dialect="sqlite")
    storage.ensure_schema()
    app = FastAPI()
    pilot_scope = None
    if _TEST_RECEIPTS:
        from nico.runtime_deployment_commit_resolution import _install_durable_explicit_sha_intake
        from nico.self_serve_candidate.issuer_policy import current_native_policy
        from scripts.requester_pilot import InertPilotController, _PrivatePilotRoutes

        pilot_scope = current_native_policy(pilot=True)
        assert pilot_scope is not None
        controller = InertPilotController(storage, pilot_scope)
        app.state.comprehensive_api_controller = controller
        app.add_middleware(_PrivatePilotRoutes)
        _install_durable_explicit_sha_intake()
    else:
        controller = ComprehensiveApiController(ComprehensiveRunService(storage, {}))
        ordinary.register_comprehensive_api_routes(app, controller=controller)
    service = controller._service

    if os.environ.get("NICO_REQUESTER_HANDOFF_ENABLED") == "1":
        from nico.admin_security import ADMIN_TOKEN_ENV, COMPREHENSIVE_OPERATOR_PASSWORD_ENV, SARA_OPERATOR_PASSWORD_ENV
        from nico.self_serve_candidate import report_issuance
        from tests.test_self_serve_report_issuance import eligible_requester_package

        assert all(name not in os.environ for name in (
            ADMIN_TOKEN_ENV, COMPREHENSIVE_OPERATOR_PASSWORD_ENV, SARA_OPERATOR_PASSWORD_ENV,
        )), "NICO's requester issuer must work without any legacy operator credential"

        with closing(connect()) as connection, connection:
            connection.execute(EDITIONS)
            connection.execute(GRANT_SCHEMA)
            connection.execute("CREATE TABLE fixture_jobs(run_id TEXT PRIMARY KEY, actor INTEGER, locale TEXT)")
            connection.execute("CREATE TABLE fixture_renders(run_id TEXT, locale TEXT)")

        render_pdf = report_issuance._prepare_automated_delivery_pdf

        def counted_render(record, *, expected_artifact_identity, native_requester, pilot=False):
            assert native_requester is True
            result = render_pdf(record, expected_artifact_identity=expected_artifact_identity,
                                native_requester=native_requester, pilot=pilot)
            identity = record["identity"]
            with closing(connect()) as connection, connection:
                connection.execute("INSERT INTO fixture_renders VALUES (?, ?)", (identity["run_id"], identity["report_language"]))
            return result

        report_issuance._prepare_automated_delivery_pdf = counted_render

        marked_continuation = controller.continue_run if _TEST_RECEIPTS else None

        def inert_job(run_id, payload, *, browser_projection):
            assert browser_projection is True and payload == {}
            # Both paths use the original accepted run and the mounted dispatcher.
            # The marked controller produces the disclosed test receipt.
            record = service.load_read_only(run_id)
            identity = record["identity"]
            reservation = service.load_public_intake(run_id)
            assert reservation and reservation["status"] == "accepted"
            assert identity["repository"] == FORM["repository"]
            assert identity["commit_sha"] == reservation["accepted_commit_sha"] == reservation["payload"]["requester_binding"]["source_commit"]
            assert identity["customer_id"] == f"github-user-{OWNER}"
            with closing(connect()) as connection, connection:
                connection.execute("INSERT INTO fixture_jobs VALUES (?, ?, ?)", (run_id, OWNER, identity["report_language"]))
            if marked_continuation is not None:
                assert reservation["payload"]["requester_binding"]["pilot"] is True
                return marked_continuation(run_id, payload, browser_projection=browser_projection)
            for stage in COMPREHENSIVE_STAGES[len(record["completed_stages"]):]:
                result = {"status": "complete", "summary": stage}
                if stage == "immutable_repository_snapshot":
                    result["snapshot"] = {"tree_sha": "b" * 40}
                if stage == "dependency_security_static_analysis":
                    result["scan_id"] = "synthetic-review"
                if stage == FINAL_REPORT_STAGE_ID:
                    package = eligible_requester_package(identity, "synthetic-" + run_id)
                    result.update(report_package=package, assessment=package["json"]["assessment"])
                if stage == "client_acceptance_pending":
                    result["status"] = "review_required"
                updated = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
                record = storage.save(updated, expected_revision=record["revision"])

        def no_acquisition(*args, **kwargs):
            raise AssertionError("the synthetic dispatcher must never acquire source")

        # Keep the real admission/acknowledgment boundary. Replacing the
        # dispatcher itself runs the entire synthetic report inside POST /accept.
        # Only this dedicated controller can receive the local continuation.
        def observed_job(run_id, payload, *, browser_projection):
            try:
                return inert_job(run_id, payload, browser_projection=browser_projection)
            except Exception:
                # The real dispatcher contains worker failures. Surface a safe
                # fixture-only signal without disclosing request or report bytes.
                (directory / f"fixture-worker-failed-{run_id}").touch()
                raise

        controller.continue_run = observed_job
        ordinary.capture_repository_snapshot = no_acquisition
        if not _TEST_RECEIPTS:
            verify = report_issuance.analyzers_allow_issuance

            def observe_evidence(record, canonical, reservation):
                allowed = verify(record, canonical, reservation)
                if not allowed:
                    (directory / ("evidence-refused-" + record["identity"]["run_id"])).touch()
                return allowed

            report_issuance.analyzers_allow_issuance = observe_evidence

        class ObservedStore(RequesterReportStore):
            def candidate_page(self, policy, after):
                with closing(connect()) as connection:
                    terminal = connection.execute("SELECT 1 FROM nico_comprehensive_runs WHERE terminal LIMIT 1").fetchone()
                page = super().candidate_page(policy, after)
                if terminal and policy.recipient_actor_id == COLLEAGUE:
                    assert page["runs"] == []
                    (directory / "wrong-actor-scan-observed").touch()
                return page

        reports = RequesterReports(ObservedStore(connect, dialect="sqlite", pilot=_TEST_RECEIPTS),
                                   client_factory=provider_client, pilot_scope=pilot_scope)
        runtime_mount._configured_handoff = lambda app, store: OrdinaryRequesterHandoff(
            resolve_target=target, accept=accept_ordinary_request, clock=monotonic, key=token_bytes(32), store=store,
            reports=reports, pilot_scope=pilot_scope,
        )
    runtime_mount._ISSUER_INTERVAL_SECONDS = 0.2
    runtime_mount._exchange = exchange
    # The fixture adapts the mounted OAuth stores' parameter markers to SQLite.
    # The real ordinary run, reservation, grant and edition stores all use SQLite.
    runtime_mount._configured_factory = lambda app: connect
    if not runtime_mount.install_requester_prefill(app, pilot=_TEST_RECEIPTS):
        raise RuntimeError("fixture_requester_routes_not_mounted")
    uvicorn.run(_observe_accept_retry(app, directory), host="127.0.0.1", port=port, access_log=False, log_config=None,
                ssl_certfile=str(directory / "cert"), ssl_keyfile=str(directory / "key"))


def _observe_accept_retry(app, directory):
    trace = directory / "accept-status"

    def record(event):
        with trace.open("a", encoding="ascii") as log:
            print(event, file=log)

    async def observed(scope, receive, send):
        if scope["type"] != "http" or scope["path"] != _BACKEND_PREFIX + "/direct-v1/accept" or scope["method"] != "POST":
            return await app(scope, receive, send)
        record("received")

        async def observe_status(message):
            if message["type"] == "http.response.start":
                record(message["status"])
            await send(message)

        return await app(scope, receive, observe_status)

    return observed


def _prove_accept_retry(page, directory, submission, run_id, locale):
    # The submitted receipt is already visible. Only a single sequential
    # replay can append /accept events between here and the browser response.
    with (directory / "accept-status").open(encoding="ascii") as trace:
        trace.seek(0, os.SEEK_END)
        started = monotonic()
        status, receipt = page.evaluate(
            """async ([url, body, expected]) => {
                let status = null;
                try {
                    const r = await fetch(url, {method: 'POST',
                        headers: {'Content-Type': 'application/json'}, body});
                    status = r.status;
                    const value = await r.json();
                    if (value && Object.keys(value).length === 1 &&
                        typeof value.run_id === 'string' && /^comprun_[0-9a-f]{32}$/.test(value.run_id)) {
                        return [status, value.run_id === expected ? 'original' : 'different'];
                    }
                } catch {}
                return [status, 'none'];
            }""", [_ACCEPT, submission.request.post_data, run_id],
        )
        elapsed = round((monotonic() - started) * 1000)
        events = trace.read().splitlines()
    received = "received" in events
    upstream = next((int(event) for event in events if event.isdecimal()), None)
    print(f"Mounted {locale} retry: http_status={status} elapsed_ms={elapsed} "
          f"backend_received={received} backend_status={upstream} receipt={receipt}", flush=True)
    assert received, "retry_did_not_reach_backend"
    assert upstream is not None, "retry_backend_response_not_observed"
    assert events == ["received", str(upstream)], "retry_backend_exchange_count"
    assert upstream == 200, "retry_backend_rejected"
    assert status == 200, "retry_relay_failed"
    assert receipt != "none", "retry_invalid_receipt"
    assert receipt == "original", "retry_different_run"


def _fixture_provider(directory, account):
    """Serve the synthetic browser return over a loopback-only TLS connection."""
    class Provider(BaseHTTPRequestHandler):
        timeout = _FIXTURE_TUNNEL_IDLE_SECONDS

        def handle(self):
            try:
                self.connection.do_handshake()
            except OSError:
                return
            super().handle()

        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.headers.get("Host") != "github.com" or len(self.path) > 4096:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            try:
                target = urlsplit(self.path)
                args = parse_qs(target.query, max_num_fields=16)
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            state = args.get("state", [])
            if (target.path != "/login/oauth/authorize" or args.get("redirect_uri") != [_BACKEND + _CALLBACK]
                    or len(state) != 1 or not state[0] or account["selected"] not in ("owner", "colleague")):
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            callback = _BACKEND + _CALLBACK + "?" + urlencode({"code": account["selected"], "state": state[0]})
            body = ('<a id="fixture-return" href="' + callback.replace("&", "&amp;") + '">Return</a>').encode()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(directory / "cert", directory / "key")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    try:
        # Keep TLS negotiation out of the server's accept loop.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    except Exception:
        server.server_close()
        raise
    Thread(target=server.serve_forever, daemon=True).start()
    return server


def _proxy(front, back, provider):
    # The provider name is mapped only to the synthetic listener, never public DNS.
    ports = {"nico.front.test:443": front, "nico.back.test:443": back, "github.com:443": provider}

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_CONNECT(self):
            if self.path not in ports:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            with socket.create_connection(("127.0.0.1", ports[self.path]), timeout=5) as app:
                self.send_response_only(200, "Connection established")
                self.end_headers()
                peers = self.connection, app
                try:
                    while readable := select(peers, (), (), _FIXTURE_TUNNEL_IDLE_SECONDS)[0]:
                        for source in readable:
                            data = source.recv(65536)
                            if not data:
                                return
                            target = app if source is self.connection else self.connection
                            target.sendall(data)
                except OSError:
                    return

    proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    Thread(target=proxy.serve_forever, daemon=True).start()
    return proxy


def _port():
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _ready(process, port):
    deadline = monotonic() + 20
    while process.poll() is None and monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.25):
                return
        except OSError:
            sleep(.1)
    raise RuntimeError("mounted_requester_fixture_start_failed")


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _wire_cookie(headers, name, *, age, same_site):
    matches = [value for value in headers.get_all("Set-Cookie", []) if value.startswith(name + "=")]
    assert len(matches) == 1, "fixture_cookie_count"
    raw = matches[0]
    parsed = SimpleCookie()
    parsed.load(raw)
    assert set(parsed) == {name}, "fixture_cookie_parse"
    assert bool(parsed[name].value) == (age > 0), "fixture_cookie_value"
    attrs = {part.strip().lower() for part in raw.split(";")[1:]}
    assert attrs == {"path=/", "secure", "httponly", f"max-age={age}", f"samesite={same_site}"}
    return raw.split(";", 1)[0]


def _wire_proof(front, back, cert, path, locale, commissioned):
    """Inspect independent TLS responses from the two mounted fixture origins."""
    context = ssl.create_default_context(cafile=str(cert))
    ports = {_ORIGIN: front, _BACKEND: back}

    def request(origin, method, target, *, body=None, headers=None):
        with closing(HTTPSConnection("127.0.0.1", ports[origin], context=context, timeout=8)) as connection:
            connection.request(method, target, body=body, headers={"Host": urlsplit(origin).netloc, **(headers or {})})
            with closing(connection.getresponse()) as response:
                return response.status, response.headers, response.read(16384)

    status, _, _ = request(_ORIGIN, "GET", "/requester/self-serve/callback")
    assert 400 <= status < 500, "legacy_frontend_callback_open"
    status, headers, body = request(
        _ORIGIN, "POST", "/requester/self-serve/sign-in",
        body=json.dumps({"repository": FORM["repository"], "full_name": "Fixture Wire",
                         "permission_attested": True, "terms_shown": "ordinary-v1", "locale": locale}),
        headers={"Origin": _ORIGIN, "Content-Type": "application/json"},
    )
    assert status == 200 and len(headers.get_all("Set-Cookie", [])) == 1, "wire_sign_in_failed"
    finish = _wire_cookie(headers, _COMPLETION_COOKIE, age=300, same_site="lax")
    launch = json.loads(body)
    assert set(launch) == {"action", "launch", "protocol"} and launch["protocol"] == "direct-return-v1"
    assert launch["action"] == _BACKEND + _START
    form = urlencode({"launch": launch["launch"]})
    launch_headers = {"Origin": _ORIGIN, "Content-Type": "application/x-www-form-urlencoded"}
    status, headers, _ = request(_BACKEND, "POST", _START, body=form, headers=launch_headers)
    assert status == 303 and len(headers.get_all("Set-Cookie", [])) == 1
    oauth = _wire_cookie(headers, _OAUTH_COOKIE, age=300, same_site="lax")
    authorization = urlsplit(headers["Location"])
    assert (authorization.scheme, authorization.netloc, authorization.path) == (
        "https", "github.com", "/login/oauth/authorize")
    args = parse_qs(authorization.query)
    assert args["redirect_uri"] == [_BACKEND + _CALLBACK] and args["code_challenge_method"] == ["S256"]
    assert len(args["code_challenge"]) == 1 and len(args["code_challenge"][0]) == 43
    assert request(_BACKEND, "POST", _START, body=form, headers=launch_headers)[0] == 403

    callback = _CALLBACK + "?" + urlencode({"code": "owner", "state": args["state"][0]})
    status, headers, _ = request(_BACKEND, "GET", callback, headers={"Cookie": oauth})
    assert status == 303 and headers["Location"] == _ORIGIN + _COMPLETE
    assert headers["Referrer-Policy"] == "no-referrer" and len(headers.get_all("Set-Cookie", [])) == 1
    _wire_cookie(headers, _OAUTH_COOKIE, age=0, same_site="lax")
    assert request(_BACKEND, "GET", callback, headers={"Cookie": oauth})[0] == 403

    status, headers, _ = request(_ORIGIN, "GET", _COMPLETE, headers={"Cookie": finish})
    assert status == 303 and headers.get("Location") == path, "wire_completion_failed"
    assert len(headers.get_all("Set-Cookie", [])) == 2, "wire_completion_cookie_count"
    issued = _wire_cookie(headers, _receipt_name(commissioned), age=120, same_site="strict")
    _wire_cookie(headers, _COMPLETION_COOKIE, age=0, same_site="lax")
    status, _, _ = request(_ORIGIN, "GET", _COMPLETE, headers={"Cookie": finish})
    assert 400 <= status < 500, "wire_completion_replayed"
    status, _, _ = request(_ORIGIN, "GET", _PREFILL, headers={"Cookie": issued, "Sec-Fetch-Site": "same-origin"})
    assert status == 200, "wire_fixture_not_consumed"
    print(f"Mounted direct return and one-time completion verified for {locale}", flush=True)


def _prove(browser, proxy, path, locale, commissioned, directory, account, *, expected_commit, initially_unapproved):
    from playwright.sync_api import expect
    # Ignore only the ephemeral test certificate. The proxy has no route to the internet.
    with browser.new_context(proxy={"server": proxy}, ignore_https_errors=True, service_workers="block") as context:
        account["selected"] = "owner"
        launch_stage = "before-backend-start"

        def respond(route):
            nonlocal launch_stage
            url = urlsplit(route.request.url)
            if route.request.url.startswith(_PROVIDER):
                # Redirect-chain requests may bypass Playwright route callbacks.
                # The loopback CONNECT target serves the same exact provider GET.
                assert route.request.method == "GET"
                route.continue_()
                launch_stage = "provider-request-intercepted"
            elif f"{url.scheme}://{url.netloc}" == _ORIGIN:
                assert url.path not in ("/requester/self-serve/callback", _CALLBACK)
                assert not {"code", "state"}.intersection(parse_qs(url.query))
                referrer = urlsplit(route.request.headers.get("referer", ""))
                assert referrer.path != _CALLBACK
                if url.path == _COMPLETE:
                    assert not url.query
                route.continue_()
            elif f"{url.scheme}://{url.netloc}" == _BACKEND and url.path in (_START, _CALLBACK):
                if url.path == _START and route.request.method == "POST":
                    launch_stage = "backend-start-intercepted"
                route.continue_()
            else:
                route.abort()

        context.route("**/*", respond)
        page = context.new_page()
        page.set_default_timeout(12000)
        start_result = "not-observed"

        def observe_start(response):
            nonlocal start_result
            if response.url == _BACKEND + _START and response.request.method == "POST":
                code = response.status
                start_result = ("redirect-303" if code == 303 else "rejected"
                                if 400 <= code < 500 else "server-error" if 500 <= code < 600 else "other")

        page.on("response", observe_start)
        with page.expect_response(_ORIGIN + _PREFILL) as initialized:
            assert page.goto(_ORIGIN + path).status == 200
        assert initialized.value.status == 204
        fields = page.locator("form input:not([type=checkbox])")
        box = page.get_by_role("checkbox")
        submit = page.locator("form button[type=submit]")
        repo = FORM["repository"]
        full_name = "María Núñez" if locale == "es-MX" else "Morgan Smith"
        fields.nth(0).fill(repo)
        fields.nth(1).fill(full_name)
        box.check()
        # Observe this click's relay result before starting the navigation deadline.
        with page.expect_response(
            lambda response: response.url == _ORIGIN + "/requester/self-serve/sign-in"
            and response.request.method == "POST",
            timeout=_RELAY_RESPONSE_TIMEOUT_MS,
        ) as sign_in:
            submit.click()
        assert sign_in.value.status == 200, "mounted_sign_in_relay_refused"
        try:
            page.wait_for_url(_PROVIDER + "**")
        except Exception:
            print(f"Mounted sign-in navigation failed: {launch_stage}; backend={start_result}", flush=True)
            raise
        front_cookies = {c["name"] for c in context.cookies(_ORIGIN)}
        railway_cookies = {c["name"] for c in context.cookies(_BACKEND)}
        assert _COMPLETION_COOKIE in front_cookies and _OAUTH_COOKIE not in front_cookies
        assert _OAUTH_COOKIE in railway_cookies and _COMPLETION_COOKIE not in railway_cookies
        with page.expect_response(lambda r: r.url.startswith(_BACKEND + _CALLBACK + "?")) as redirect:
            page.locator("#fixture-return").click()
        response = redirect.value
        assert response.status == 303 and response.headers["location"] == _ORIGIN + _COMPLETE
        reported = sum(item["name"].lower() == "set-cookie" for item in response.headers_array())
        print(f"WebKit protocol reported {reported} callback cookie field(s) for {locale}", flush=True)
        page.wait_for_url(_ORIGIN + path)
        jar = {cookie["name"]: cookie for cookie in context.cookies(_ORIGIN)}
        assert _COMPLETION_COOKIE not in jar and _OAUTH_COOKIE not in jar
        assert _OAUTH_COOKIE not in {c["name"] for c in context.cookies(_BACKEND)}, "browser_oauth_binding_not_cleared"
        receipt = jar.get(_receipt_name(commissioned))
        assert receipt and receipt["secure"] and receipt["httpOnly"] and receipt["sameSite"] == "Strict", (
            "browser_prefill_cookie_not_accepted"
        )
        expect(fields.nth(0)).to_have_value(repo)
        expect(fields.nth(1)).to_have_value(full_name)
        expect(box).to_be_checked()
        if not commissioned:
            assert page.evaluate("path => fetch(path, {cache: 'no-store'}).then(r => r.status)", _PREFILL) == 204
            print(f"Mounted requester form restored once in WebKit: {locale}", flush=True)
            return None

        if _TEST_RECEIPTS:
            expect(page.get_by_text("Prueba de descarga privada" if locale == "es-MX" else "Private download test",
                                    exact=True).first).to_be_visible()
            label = "Solicitar los PDF de prueba" if locale == "es-MX" else "Request test PDFs"
        else:
            label = "Solicitar evaluación" if locale == "es-MX" else "Request assessment"
        def is_accept(request):
            return request.url == _ORIGIN + _ACCEPT and request.method == "POST"

        # Verify an actual browser POST separately from its bounded relay result.
        # A stalled click must not be misreported as a slow backend response.
        with page.expect_response(lambda result: is_accept(result.request),
                                  timeout=_RELAY_RESPONSE_TIMEOUT_MS) as submitted:
            with page.expect_request(is_accept, timeout=6000):
                page.get_by_role("button", name=label, exact=True).click()
        assert submitted.value.status == 200, f"ordinary_request_refused:{submitted.value.status}"
        run_id = submitted.value.json()["run_id"]
        assert is_canonical_run_id(run_id)
        receipt_text = page.get_by_role("status").locator("code")
        expect(receipt_text).to_have_text(run_id)
        _prove_accept_retry(page, directory, submitted.value, run_id, locale)
        print("Mounted commissioned stage: reload", flush=True)
        page.reload()
        expect(receipt_text).to_have_text(run_id)
        print("Mounted commissioned stage: requester standing", flush=True)
        if initially_unapproved:
            deadline = monotonic() + 20
            while not (directory / "wrong-actor-scan-observed").is_file():
                _require_fixture_worker(directory, run_id)
                if monotonic() >= deadline:
                    raise AssertionError("NICO did not scan the terminal run under the nonmatching policy")
                sleep(0.1)
            # The unprivileged requester has a completed run. The independent
            # NICO policy currently authorizes only a different synthetic actor.
            status = page.evaluate("""async run_id => {
                const r = await fetch('/requester/self-serve/progress', {method: 'POST',
                  signal: AbortSignal.timeout(20000),
                  headers: {'Content-Type':'application/json'}, body: JSON.stringify({run_id})});
                return [r.status, await r.json()];
            }""", run_id)
            assert status[0] == 200 and status[1]["status"] == "completed" and status[1]["available_locales"] == []
            assert page.evaluate("""async run_id => (await fetch('/requester/self-serve/download', {
                method: 'POST', signal: AbortSignal.timeout(20000), headers: {'Content-Type':'application/json'},
                body: JSON.stringify({run_id, locale:'en'})})).status""", run_id) == 404
        if not _TEST_RECEIPTS:
            if initially_unapproved:
                _write_policy(directory, OWNER)
            # Wait for this actor's actual ordinary evidence decision. A disabled
            # issuer, an invalid session or an unhealthy worker cannot pass here.
            deadline = monotonic() + 20
            while not (directory / ("evidence-refused-" + run_id)).is_file():
                _require_fixture_worker(directory, run_id)
                if monotonic() >= deadline:
                    raise AssertionError("ordinary missing-evidence decision was not observed")
                sleep(0.1)
            with closing(sqlite3.connect(f"file:{directory / 'synthetic.sqlite'}?mode=ro", uri=True)) as db:
                assert db.execute("SELECT commit_sha FROM nico_comprehensive_runs WHERE run_id=?", (run_id,)).fetchone() == (expected_commit,)
                for table in ("nico_self_serve_report_grants", "nico_self_serve_retained_editions"):
                    assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE run_id=?", (run_id,)).fetchone() == (0,)
            for language in ("en", "es-MX"):
                result = page.evaluate("""async ([run_id, locale]) => {
                    const response = await fetch('/requester/self-serve/download', {method:'POST',
                      headers:{'Content-Type':'application/json'}, body:JSON.stringify({run_id, locale})});
                    return [response.status, response.headers.get('Content-Type')];
                }""", [run_id, language])
                assert result[0] == 404 and result[1].startswith("application/json")
            print(f"Ordinary synthetic stage rows withheld both private PDFs in WebKit: {locale}", flush=True)
            return run_id

        # Background issuance must finish even if the browser goes offline.
        print("Mounted commissioned stage: offline issuance", flush=True)
        context.set_offline(True)
        try:
            approved = _wait_for_approved(directory, run_id, expected_commit)
        finally:
            context.set_offline(False)
        refresh = "Actualizar progreso" if locale == "es-MX" else "Refresh progress"
        page.get_by_role("button", name=refresh, exact=True).click()
        print("Mounted commissioned stage: original download pair", flush=True)
        _download_pair(page, path, locale, run_id, approved)
        print("Mounted commissioned stage: fresh sign-in recovery", flush=True)
        _prove_private_return(context, page, path, locale, run_id, approved)
        print("Mounted commissioned stage: different requester denial", flush=True)
        account["selected"] = "colleague"
        context.clear_cookies()
        with page.expect_response(_ORIGIN + _PREFILL):
            page.reload()
        link = "Volver a mi prueba de descarga con GitHub" if locale == "es-MX" else "Return to my download test with GitHub"
        page.get_by_role("button", name=link).click()
        page.wait_for_url(_PROVIDER + "**")
        with page.expect_response(_ORIGIN + _COMPLETE) as denied:
            page.locator("#fixture-return").click()
        assert denied.value.status == 404
        print(f"NICO issued the disclosed private fixture pair for the original requester: {locale}", flush=True)
        return run_id


def _prove_private_return(context, page, path, locale, run_id, approved):
    from playwright.sync_api import expect
    spanish = locale == "es-MX"
    context.clear_cookies()
    if spanish:
        page.evaluate("window.localStorage.clear()")
    with page.expect_response(_ORIGIN + _PREFILL):
        page.reload()
    if spanish:
        page.get_by_text("Abrir una prueba de descarga con su ID", exact=True).click()
        page.locator("details input").fill(run_id)
        page.locator("details").get_by_role("button", name="Continuar con GitHub", exact=True).click()
    else:
        page.get_by_role("button", name="Return to my download test with GitHub").click()
    page.wait_for_url(_PROVIDER + "**")
    with page.expect_response(_ORIGIN + _COMPLETE) as returned:
        page.locator("#fixture-return").click()
    assert returned.value.status == 200
    assert returned.value.headers["content-type"].startswith("text/html")
    page.wait_for_url(_ORIGIN + path)
    expect(page.get_by_role("status").locator("code")).to_have_text(run_id)
    _download_pair(page, path, locale, run_id, approved)
    _prove_pending_download_denied(page, locale)
    # A missing local credential at download time must still deliver the same
    # edition after GitHub verification, without navigating away from this page.
    context.clear_cookies()
    page.get_by_role("button", name="Descargar PDF de prueba en inglés" if spanish else "Download English test PDF",
                     exact=True).click()
    verify = "Verificar con GitHub para descargar (en)" if spanish else "Verify with GitHub to download (en)"
    expect(page.get_by_role("button", name=verify, exact=True)).to_be_visible()
    expect(page.get_by_role("progressbar")).to_have_count(0)
    for label in (("Descargar PDF de prueba en inglés", "Descargar PDF de prueba en español de México") if spanish else
                  ("Download English test PDF", "Download Mexican Spanish test PDF")):
        expect(page.get_by_role("button", name=label, exact=True)).to_have_count(0)
    with page.expect_popup() as window:
        page.get_by_role("button", name=verify, exact=True).click()
    popup = window.value
    popup.wait_for_url(_PROVIDER + "**")
    assert popup.evaluate("window.opener === null")
    with popup.expect_download() as recovered:
        popup.locator("#fixture-return").click()
    assert recovered.value.suggested_filename == f"nico-{run_id}-en.pdf"
    assert recovered.value.path().read_bytes() == approved["en"]
    assert page.url == _ORIGIN + path
    popup.close()
    print(f"Requester progress and both exact PDF downloads after fresh sign-in verified in WebKit: {locale}", flush=True)


def _prove_pending_download_denied(page, locale):
    """A newer denied progress read wins over an earlier, authorized PDF reply."""
    from playwright.sync_api import expect

    spanish = locale == "es-MX"
    refresh = page.get_by_role("button", name="Actualizar progreso" if spanish else "Refresh progress", exact=True)
    download = page.get_by_role("button", name="Descargar PDF de prueba en inglés" if spanish else "Download English test PDF", exact=True)
    # Hold the legitimately returned bytes of this fixture in memory while the
    # progress request receives a newer decision. Model already-buffered HTTP.
    page.evaluate("""status => {
        const fetch = window.fetch.bind(window);
        const create = URL.createObjectURL;
        const state = window.readRace = {pdfURLs: 0, restore() {
            window.fetch = fetch;
            URL.createObjectURL = create;
        }};
        URL.createObjectURL = blob => {
            if (blob.type === 'application/pdf') state.pdfURLs++;
            return create.call(URL, blob);
        };
        window.fetch = async (url, options) => {
            if (url.endsWith('/progress')) return new Promise(resolve => {
                state.deny = () => resolve(new Response(null, {status}));
            });
            const response = await fetch(url, options);
            if (!url.endsWith('/download')) return response;
            if (!response.ok) throw new Error('Authorized fixture PDF required');
            const buffered = new Response(await response.blob(), {headers: response.headers});
            return new Promise(resolve => {state.deliver = () => resolve(buffered)});
        };
    }""", 404 if spanish else 401)
    try:
        refresh.click()
        page.wait_for_function("typeof window.readRace.deny === 'function'")
        download.click()
        page.wait_for_function("typeof window.readRace.deliver === 'function'")
        page.evaluate("window.readRace.deny()")
        expect(page.get_by_role("progressbar")).to_have_count(0)
        expect(download).to_have_count(0)
        page.evaluate("window.readRace.deliver()")
        expect(refresh).to_be_enabled()
        assert page.evaluate("window.readRace.pdfURLs") == 0, "buffered PDF exposed after requester denial"
    finally:
        page.evaluate("window.readRace.restore(); delete window.readRace")
    refresh.click()
    expect(download).to_be_visible()


def _download_pair(page, path, locale, run_id, approved):
    from playwright.sync_api import expect
    spanish = locale == "es-MX"
    expect(page.get_by_text("Revisión humana: No" if spanish else "Human reviewed: No", exact=True)).to_be_visible()
    for language, label in (
        ("en", "Descargar PDF de prueba en inglés" if spanish else "Download English test PDF"),
        ("es-MX", "Descargar PDF de prueba en español de México" if spanish else "Download Mexican Spanish test PDF"),
    ):
        with page.expect_download() as saved:
            page.get_by_role("button", name=label, exact=True).click()
        assert saved.value.suggested_filename == f"nico-{run_id}-{language}.pdf"
        assert saved.value.path().read_bytes() == approved[language]
        assert page.url == _ORIGIN + path


def _write_policy(directory, actor):
    policy = {"app_id": APP, "installation_id": INSTALLATION, "repository_id": REPOSITORY,
              "recipient_actor_id": actor}
    if _TEST_RECEIPTS:
        policy.update(policy="ordinary-zero-review-en-es-MX-v1", commit_sha=COMMIT)
    else:
        policy.update(policy="ordinary-zero-review-en-es-MX-v2", commit_source="accepted_request")
    temp = directory / "next-policy.json"
    temp.write_text(json.dumps(policy), encoding="utf-8")
    temp.chmod(0o400)
    temp.replace(directory / "issuer-policy.json")


def _require_fixture_worker(directory, run_id):
    if (directory / f"fixture-worker-failed-{run_id}").is_file():
        raise AssertionError("owned synthetic continuation failed")


def _wait_for_approved(directory, run_id, expected_commit):
    deadline = monotonic() + 60
    with closing(sqlite3.connect(f"file:{directory / 'synthetic.sqlite'}?mode=ro", uri=True)) as db:
        while monotonic() < deadline:
            _require_fixture_worker(directory, run_id)
            active = db.execute("SELECT 1 FROM nico_self_serve_report_grants WHERE run_id=? AND state='active'",
                                (run_id,)).fetchone()
            if active:
                return _approved_bytes(directory, run_id, expected_commit)
            sleep(0.2)
    raise AssertionError("NICO background issuer did not activate the terminal run")


def _approved_bytes(directory, run_id, expected_commit):
    # Independent, read-only evidence from the DB. No renderer, issuer route,
    # grant writes or regenerated bytes are used as the download oracle.
    with closing(sqlite3.connect(f"file:{directory / 'synthetic.sqlite'}?mode=ro", uri=True)) as db:
        rows = db.execute("""
            SELECT e.locale,e.content,e.digest,e.size,g.seals_json,g.authority_json,r.commit_sha
            FROM nico_self_serve_retained_editions e
            JOIN nico_self_serve_report_grants g USING(run_id, revision)
            JOIN nico_comprehensive_runs r USING(run_id, revision)
            WHERE e.run_id=? AND g.state='active'
        """, (run_id,)).fetchall()
    assert len(rows) == 2
    result = {}
    for language, raw, digest, size, seals, authority, commit in rows:
        bound = json.loads(authority)
        assert bound["run_id"] == run_id and bound["actor_id"] == OWNER and bound["commit"] == commit == expected_commit
        assert bound["scope"] == {"app_id": APP, "installation_id": INSTALLATION, "repository_id": REPOSITORY}
        assert json.loads(seals)[language] == {"sha256": digest, "size": size}
        assert sha256(raw).hexdigest() == digest and len(raw) == size
        assert _TEST_RECEIPTS and bound["issuer"] == "nico-pilot"
        receipt_page, = PdfReader(BytesIO(raw), strict=True).pages
        cover = " ".join(receipt_page.extract_text().split())
        assert HEADINGS[language] in cover and DISCLOSURES[language] in cover
        label = {"en": "Human reviewed NO", "es-MX": "Revisión humana NO"}[language]
        authorizer = {"en": "Issuer NICO", "es-MX": "Emisor NICO"}[language]
        assert label in cover and authorizer in cover and "SARA" not in cover
        assert run_id in cover and FORM["repository"] in cover and expected_commit in cover
        result[language] = raw
    assert set(result) == {"en", "es-MX"} and result["en"] != result["es-MX"]
    return result


@contextmanager
def _frontend_build(web):
    # Both builds come from the same checkout and installed dependencies. The
    # ordinary reviewer proof uses its original build after this process exits.
    current = web / ".next"
    private = web.parent / ".nico-webkit-test-receipts"
    with ExitStack() as stack:
        if _TEST_RECEIPTS:
            saved = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=web.parent))) / ".next"
            current.rename(saved)
            stack.callback(saved.rename, current)
            private.rename(current)
            stack.callback(current.rename, private)
        config = json.loads((current / "required-server-files.json").read_text())["config"]
        assert config["env"]["NICO_REQUESTER_PILOT_BUILD"] == ("1" if _TEST_RECEIPTS else "0")
        yield


def main():
    from playwright.sync_api import sync_playwright
    root = Path(__file__).resolve().parents[1]
    web = root / "apps/web"
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        raise SystemExit("This mounted browser proof is PR-fixture only.")
    expected = os.environ["GITHUB_SHA"]
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, timeout=5, text=True).strip()
    if actual != expected or not (web / ".next/BUILD_ID").is_file():
        raise RuntimeError("mounted_proof_requires_exact_checkout_and_completed_build")
    if any((web / f).exists() for f in (".env", ".env.local", ".env.production", ".env.production.local")):
        raise RuntimeError("fixture_rejects_application_environment_files")
    with _frontend_build(web), sync_playwright() as playwright, playwright.webkit.launch() as browser:
        for commissioned in ((True,) if _TEST_RECEIPTS else (False, True)):
            _mounted_proof(root, web, browser, commissioned)


def _mounted_proof(root, web, browser, commissioned):
    with ExitStack() as stack:
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="nico-requester-mount-")))
        front, back = _port(), _port()
        if front == back:
            raise RuntimeError("fixture_port_collision")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
             "-subj", "/CN=nico.front.test", "-addext", "subjectAltName=DNS:nico.front.test,DNS:nico.back.test,DNS:github.com,IP:127.0.0.1",
             "-keyout", str(directory / "key"), "-out", str(directory / "cert")],
            check=True, timeout=15, capture_output=True,
        )
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
        env.update(
            NICO_REQUESTER_ORIGIN=_ORIGIN, NICO_REQUESTER_GITHUB_CALLBACK=_BACKEND + _CALLBACK,
            NICO_REQUESTER_PILOT_ONLY="1" if _TEST_RECEIPTS else "0", NICO_REQUESTER_GITHUB_APP_ID=str(APP),
            NICO_REQUESTER_DIRECT_RETURN_ENABLED="1",
            NICO_REQUESTER_ENTRY_ENABLED="1", NICO_REQUESTER_PREFILL_ENABLED="1",
            NICO_REQUESTER_PREFILL_RETENTION_VERIFIED="1", NICO_REQUESTER_TERMS_REVISION="ordinary-v1",
            NICO_REQUESTER_GITHUB_CLIENT_ID="fixture_id", NICO_REQUESTER_GITHUB_CLIENT_SECRET="fixture",
            NICO_REQUESTER_BACKEND_ORIGIN=_BACKEND,
            NEXT_TELEMETRY_DISABLED="1", NODE_ENV="production", NODE_EXTRA_CA_CERTS=str(directory / "cert"),
        )
        if commissioned:
            env["NICO_REQUESTER_HANDOFF_ENABLED"] = "1"
            _write_policy(directory, OWNER if _TEST_RECEIPTS else COLLEAGUE)
        for command, cwd, port in (
            ([sys.executable, "-m", "scripts.requester_mounted_webkit_proof", "--backend",
              str(directory), str(back)], root, back),
            (["node", "-e", _FRONT, str(front), str(back), str(directory / "cert"), str(directory / "key")], web, front),
        ):
            child_env = env.copy()
            if commissioned and port == back:
                child_env.update(NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED="1",
                                 NICO_REQUESTER_ISSUER_POLICY_FILE=str(directory / "issuer-policy.json"))
            process = subprocess.Popen(command, cwd=cwd, env=child_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stack.callback(_stop, process)
            _ready(process, port)
        account = {"selected": "owner"}
        provider = _fixture_provider(directory, account)
        stack.callback(provider.server_close)
        stack.callback(provider.shutdown)
        proxy = _proxy(front, back, provider.server_port)
        stack.callback(proxy.server_close)
        stack.callback(proxy.shutdown)
        address = f"http://127.0.0.1:{proxy.server_port}"
        expected_jobs = []

        for path, locale, commit in (("/es/requester/assessment", "es-MX", COMMIT),
                                     ("/requester/assessment", "en", "d3" * 20)):
            # The synthetic default branch advances between admissions. The
            # NICO policy remains the same; each grant must pin its own run.
            if _TEST_RECEIPTS:
                # The private fixture policy is scoped to one exact commit.
                commit = COMMIT
            (directory / "simulated-github-head").write_text(commit, encoding="ascii")
            _wire_proof(front, back, directory / "cert", path, locale, commissioned)
            run_id = _prove(browser, address, path, locale, commissioned, directory, account,
                            expected_commit=commit, initially_unapproved=not _TEST_RECEIPTS and not expected_jobs)
            if commissioned:
                expected_jobs.append((run_id, OWNER, locale))
                with closing(sqlite3.connect(directory / "synthetic.sqlite")) as connection:
                    jobs = connection.execute("SELECT run_id, actor, locale FROM fixture_jobs").fetchall()
                    renders = connection.execute("SELECT locale FROM fixture_renders WHERE run_id=? ORDER BY locale",
                                                 (run_id,)).fetchall()
                expected_renders = [("en",), ("es-MX",)] if _TEST_RECEIPTS else []
                assert renders == expected_renders, "unexpected render count for the selected proof"
                assert sorted(jobs) == sorted(expected_jobs), "expected_one_inert_job_per_intake"


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--backend":
        _backend(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        try:
            main()
        except Exception as exc:
            # Browser exceptions can embed full request URLs, cookies or form fields.
            # Preserve the failing proof line without publishing those diagnostics.
            trace = exc.__traceback__
            line = 0
            while trace is not None:
                if trace.tb_frame.f_code.co_filename == __file__:
                    line = trace.tb_lineno
                trace = trace.tb_next
            raise SystemExit(f"Mounted requester proof failed at local line {line}") from None
