"""Loopback-only form proof against the locked Next build and real API router."""
from contextlib import ExitStack, closing
from io import BytesIO
from http import HTTPStatus
from http.client import HTTPSConnection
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
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from reportlab.pdfgen.canvas import Canvas
from playwright.sync_api import expect, sync_playwright
import uvicorn

from nico.self_serve_candidate import runtime_mount
from nico.self_serve_candidate.requester_reports import RequesterReports
from nico.self_serve_candidate.download_binding import DownloadUnavailable
from nico.self_serve_candidate.github_requester_standing import Standing
from nico.self_serve_candidate.github_target import VerifiedTarget
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA as STATE_SCHEMA
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA
from nico.self_serve_candidate.provider_download import VerifiedSession
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.run_identity import is_canonical_run_id

_ORIGIN = "https://nico.front.test"
_CALLBACK = "/requester/self-serve/callback"
_PROVIDER = "https://github.com/login/oauth/authorize?"
_PREFILL = "/requester/self-serve/prefill"
_ACCEPT = "/requester/self-serve/accept"
_FIXTURE_COMMIT = "bc" * 20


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
  if (typeof o !== 'object' || o.host !== '127.0.0.1' || String(o.port) !== back)
    throw new Error('non-fixture connection rejected');
  return connect.apply(this, args);
};
const application = next({dev:false, hostname:'nico.front.test', port:443, customServer:true});
application.prepare().then(() => {
  const handler = application.getRequestHandler();
  createServer({key:readFileSync(key), cert:readFileSync(cert)}, (req, res) => {
    if (req.headers.host !== 'nico.front.test') { res.writeHead(400); res.end(); return; }
    return handler(req, res);
  }).listen(Number(front), '127.0.0.1');
}).catch(() => { process.exitCode=1; });
"""


def _fixture_pdf(language):
    stream = BytesIO()
    canvas = Canvas(stream, invariant=True)
    canvas.drawString(40, 750, f"Fixture {language} - Human reviewed: No")
    canvas.save()
    return stream.getvalue()


def _receipt_name(commissioned):
    return "__Host-nico_requester_session" if commissioned else "__Host-nico_requester_prefill"


def _backend(directory, port):
    db = directory / "synthetic.sqlite"
    with closing(sqlite3.connect(db)) as cn:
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

    def exchange(_client, _key, redirect, code, state):
        if code == "fixture-code" and state.redirect_uri == redirect:
            return VerifiedSession(42, "synthetic-access")
        return None

    if os.environ.get("NICO_REQUESTER_HANDOFF_ENABLED") == "1":
        def target(session, intake):
            if session.actor_id != 42 or intake.repository not in ("Example/Wire", "Example/Fixture"):
                return None
            repo_id = 10 if intake.repository == "Example/Wire" else 11
            return VerifiedTarget(Standing(42, 7, 8, repo_id), intake.repository, _FIXTURE_COMMIT)

        def inert_job(request, *, run_id, authority, source_commit, intake):
            assert is_canonical_run_id(run_id)
            assert authority == Standing(42, 7, 8, 11) and source_commit == _FIXTURE_COMMIT
            # The browser must submit only the fixture repository after restoring it.
            assert intake.repository == "Example/Fixture" and intake.permission_attested
            with closing(connect()) as connection, connection:
                connection.execute("INSERT INTO fixture_jobs VALUES (?, ?, ?)",
                                   (run_id, authority.actor_id, intake.locale))
            return run_id

        with closing(connect()) as connection:
            connection.execute("CREATE TABLE fixture_jobs(run_id TEXT PRIMARY KEY, actor INTEGER, locale TEXT)")
            connection.commit()
        sealed = {language: _fixture_pdf(language) for language in ("en", "es-MX")}

        class FixtureReports(RequesterReports):
            def authorized_resume(self, request, run_id, session):
                with closing(connect()) as connection:
                    row = connection.execute("SELECT actor FROM fixture_jobs WHERE run_id = ?", (run_id,)).fetchone()
                if not row or row[0] != session.actor_id or session.actor_id != 42:
                    raise DownloadUnavailable

            def read(self, request, *, run_id, locale, action, session, check_session=None):
                self.authorized_resume(request, run_id, session)
                if check_session:
                    check_session()
                if action == "progress":
                    return JSONResponse({"run_id": run_id, "status": "completed", "completed_stages": 5,
                                         "total_stages": 5, "available_locales": list(sealed)})
                assert action == "download" and locale in sealed
                return Response(sealed[locale], media_type="application/pdf", headers={
                    "Content-Disposition": f'attachment; filename="nico-{run_id}-{locale}.pdf"',
                    "Content-Language": locale, "Cache-Control": "private, no-store",
                })

        runtime_mount._configured_handoff = lambda app, store: OrdinaryRequesterHandoff(
            resolve_target=target, accept=inert_job, clock=monotonic, key=token_bytes(32), store=store,
            reports=FixtureReports(None, client_factory=None),
        )
    runtime_mount._exchange = exchange
    app = FastAPI()
    app.state.comprehensive_api_controller = SimpleNamespace(
        _service=SimpleNamespace(_store=SimpleNamespace(_dialect="postgres", _connection_factory=connect)),
    )
    app.state.comprehensive_runtime = {
        "persistence_adapter": "postgres", "survives_container_replacement_verified": True,
    }
    if not runtime_mount.install_requester_prefill(app):
        raise RuntimeError("fixture_requester_routes_not_mounted")
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_config=None,
                ssl_certfile=str(directory / "cert"), ssl_keyfile=str(directory / "key"))


def _proxy(front):
    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_CONNECT(self):
            if self.path != "nico.front.test:443":
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            with socket.create_connection(("127.0.0.1", front), timeout=5) as app:
                self.send_response_only(200, "Connection established")
                self.end_headers()
                peers = self.connection, app
                try:
                    while readable := select(peers, (), (), 12)[0]:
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


def _wire_proof(front, cert, path, locale, commissioned):
    """Inspect TLS wire headers from Next on a fresh synthetic flow."""
    context = ssl.create_default_context(cafile=str(cert))

    def request(method, target, *, body=None, headers=None):
        with closing(HTTPSConnection("127.0.0.1", front, context=context, timeout=8)) as connection:
            connection.request(method, target, body=body, headers={"Host": "nico.front.test", **(headers or {})})
            with closing(connection.getresponse()) as response:
                return response.status, response.headers, response.read(16384)

    status, headers, body = request(
        "POST", "/requester/self-serve/sign-in",
        body=json.dumps({"repository": "Example/Wire", "full_name": "Fixture Wire",
                         "permission_attested": True, "terms_shown": "ordinary-v1", "locale": locale}),
        headers={"Origin": _ORIGIN, "Content-Type": "application/json"},
    )
    assert status == 200, "wire_sign_in_failed"
    authorization = urlsplit(json.loads(body)["authorization_url"])
    assert authorization.scheme == "https" and authorization.hostname == "github.com"
    states = parse_qs(authorization.query)
    assert states["redirect_uri"] == [_ORIGIN + _CALLBACK]
    start_cookie, = headers.get_all("Set-Cookie", [])
    status, headers, _ = request(
        "GET", _CALLBACK + "?" + urlencode({"code": "fixture-code", "state": states["state"][0]}),
        headers={"Cookie": start_cookie.split(";", 1)[0]},
    )
    assert status == 303 and headers.get("Location") == path, "wire_callback_failed"
    cookies = headers.get_all("Set-Cookie", [])
    assert len(cookies) == 2, "wire_callback_requires_two_set_cookie_fields"
    issued = [c for c in cookies if c.startswith(_receipt_name(commissioned) + "=")]
    cleared = [c for c in cookies if c.startswith("__Host-nico_requester_oauth=;")]
    assert len(issued) == len(cleared) == 1, "wire_callback_cookie_roles_missing"
    for raw, age, mode in ((issued[0], "120", "strict"), (cleared[0], "0", "lax")):
        attributes = {part.strip().lower() for part in raw.split(";")[1:]}
        assert attributes == {"path=/", "secure", "httponly", f"max-age={age}", f"samesite={mode}"}
    status, _, _ = request("GET", _PREFILL, headers={
        "Cookie": issued[0].split(";", 1)[0], "Sec-Fetch-Site": "same-origin",
    })
    assert status == 200, "wire_fixture_not_consumed"
    print(f"Two distinct Next callback cookie headers verified for {locale}", flush=True)


def _prove(browser, proxy, path, locale, commissioned):
    # Ignore only the ephemeral test certificate. The proxy has no route to the internet.
    with browser.new_context(proxy={"server": proxy}, ignore_https_errors=True, service_workers="block") as context:
        def respond(route):
            url = urlsplit(route.request.url)
            if route.request.url.startswith(_PROVIDER):
                args = parse_qs(url.query)
                assert args["redirect_uri"] == [_ORIGIN + _CALLBACK]
                callback = _ORIGIN + _CALLBACK + "?" + urlencode(
                    {"code": "fixture-code", "state": args["state"][0]},
                )
                route.fulfill(status=200, content_type="text/html",
                              body='<a id="fixture-return" href="' + callback.replace("&", "&amp;") + '">Return</a>')
            elif f"{url.scheme}://{url.netloc}" == _ORIGIN:
                route.continue_()
            else:
                route.abort()

        context.route("**/*", respond)
        page = context.new_page()
        page.set_default_timeout(12000)
        with page.expect_response(_ORIGIN + _PREFILL) as initialized:
            assert page.goto(_ORIGIN + path).status == 200
        assert initialized.value.status == 204
        fields = page.locator("form input:not([type=checkbox])")
        box = page.get_by_role("checkbox")
        submit = page.locator("form button[type=submit]")
        repo = "Example/Fixture"
        full_name = "María Núñez" if locale == "es-MX" else "Morgan Smith"
        fields.nth(0).fill(repo)
        fields.nth(1).fill(full_name)
        box.check()
        submit.click()
        page.wait_for_url(_PROVIDER + "**")
        before = {cookie["name"] for cookie in context.cookies(_ORIGIN)}
        assert "__Host-nico_requester_oauth" in before, "browser_binding_cookie_not_received"
        with page.expect_response(lambda r: r.url.startswith(_ORIGIN + _CALLBACK + "?")) as redirect:
            page.locator("#fixture-return").click()
        response = redirect.value
        assert response.status == 303
        reported = sum(item["name"].lower() == "set-cookie" for item in response.headers_array())
        print(f"WebKit protocol reported {reported} callback cookie field(s) for {locale}", flush=True)
        page.wait_for_url(_ORIGIN + path)
        jar = {cookie["name"]: cookie for cookie in context.cookies(_ORIGIN)}
        assert "__Host-nico_requester_oauth" not in jar, "browser_oauth_binding_not_cleared"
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

        label = "Solicitar evaluación" if locale == "es-MX" else "Request assessment"
        with page.expect_response(_ORIGIN + _ACCEPT) as submitted:
            page.get_by_role("button", name=label, exact=True).click()
        assert submitted.value.status == 200, "ordinary_request_refused"
        run_id = submitted.value.json()["run_id"]
        assert is_canonical_run_id(run_id)
        receipt_text = page.get_by_role("status").locator("code")
        expect(receipt_text).to_have_text(run_id)
        retry = page.evaluate(
            """async ([url, body]) => {
                const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body});
                return [r.status, await r.json()];
            }""",
            [_ACCEPT, submitted.value.request.post_data],
        )
        assert retry == [200, {"run_id": run_id}], "request_retry_changed_run"
        page.reload()
        expect(receipt_text).to_have_text(run_id)
        _prove_private_return(context, page, path, locale, run_id)
        print(f"Mounted ordinary request accepted and recovered in WebKit: {locale}", flush=True)
        return run_id


def _prove_private_return(context, page, path, locale, run_id):
    spanish = locale == "es-MX"
    context.clear_cookies()
    if spanish:
        page.evaluate("window.localStorage.clear()")
    with page.expect_response(_ORIGIN + _PREFILL):
        page.reload()
    if spanish:
        page.get_by_text("Abrir una evaluación con su ID", exact=True).click()
        page.locator("details input").fill(run_id)
        page.locator("details").get_by_role("button", name="Continuar con GitHub", exact=True).click()
    else:
        page.get_by_role("button", name="Return to my assessment with GitHub").click()
    page.wait_for_url(_PROVIDER + "**")
    with page.expect_response(lambda r: r.url.startswith(_ORIGIN + _CALLBACK + "?")) as returned:
        page.locator("#fixture-return").click()
    assert returned.value.status == 200
    assert returned.value.headers["content-type"].startswith("text/html")
    page.wait_for_url(_ORIGIN + path)
    expect(page.get_by_role("status").locator("code")).to_have_text(run_id)
    expect(page.get_by_text("Revisión humana: No" if spanish else "Human reviewed: No", exact=True)).to_be_visible()
    for language, label in (
        ("en", "Descargar PDF en inglés" if spanish else "Download English PDF"),
        ("es-MX", "Descargar PDF en español de México" if spanish else "Download Mexican Spanish PDF"),
    ):
        with page.expect_download() as saved:
            page.get_by_role("button", name=label, exact=True).click()
        assert saved.value.suggested_filename == f"nico-{run_id}-{language}.pdf"
        assert saved.value.path().read_bytes() == _fixture_pdf(language)
        assert page.url == _ORIGIN + path
    # A missing local credential at download time must still deliver the same
    # edition after GitHub verification, without navigating away from this page.
    context.clear_cookies()
    page.get_by_role("button", name="Descargar PDF en inglés" if spanish else "Download English PDF",
                     exact=True).click()
    verify = "Verificar con GitHub para descargar (en)" if spanish else "Verify with GitHub to download (en)"
    with page.expect_popup() as window:
        page.get_by_role("button", name=verify, exact=True).click()
    popup = window.value
    popup.wait_for_url(_PROVIDER + "**")
    assert popup.evaluate("window.opener === null")
    with popup.expect_download() as recovered:
        popup.locator("#fixture-return").click()
    assert recovered.value.suggested_filename == f"nico-{run_id}-en.pdf"
    assert recovered.value.path().read_bytes() == _fixture_pdf("en")
    assert page.url == _ORIGIN + path
    popup.close()
    print(f"Requester progress and both exact PDF downloads after fresh sign-in verified in WebKit: {locale}", flush=True)


def main():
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
    with sync_playwright() as playwright, playwright.webkit.launch() as browser:
        for commissioned in (False, True):
            _mounted_proof(root, web, browser, commissioned)


def _mounted_proof(root, web, browser, commissioned):
    with ExitStack() as stack:
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="nico-requester-mount-")))
        front, back = _port(), _port()
        if front == back:
            raise RuntimeError("fixture_port_collision")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
             "-subj", "/CN=nico.front.test", "-addext", "subjectAltName=DNS:nico.front.test,IP:127.0.0.1",
             "-keyout", str(directory / "key"), "-out", str(directory / "cert")],
            check=True, timeout=15, capture_output=True,
        )
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
        env.update(
            NICO_REQUESTER_ORIGIN=_ORIGIN, NICO_REQUESTER_GITHUB_CALLBACK=_ORIGIN + _CALLBACK,
            NICO_REQUESTER_ENTRY_ENABLED="1", NICO_REQUESTER_PREFILL_ENABLED="1",
            NICO_REQUESTER_PREFILL_RETENTION_VERIFIED="1", NICO_REQUESTER_TERMS_REVISION="ordinary-v1",
            NICO_REQUESTER_GITHUB_CLIENT_ID="fixture_id", NICO_REQUESTER_GITHUB_CLIENT_SECRET="fixture",
            NICO_REQUESTER_BACKEND_ORIGIN=f"https://127.0.0.1:{back}",
            NEXT_TELEMETRY_DISABLED="1", NODE_ENV="production", NODE_EXTRA_CA_CERTS=str(directory / "cert"),
        )
        if commissioned:
            env["NICO_REQUESTER_HANDOFF_ENABLED"] = "1"
        for command, cwd, port in (
            ([sys.executable, "-m", "scripts.requester_mounted_webkit_proof", "--backend",
              str(directory), str(back)], root, back),
            (["node", "-e", _FRONT, str(front), str(back), str(directory / "cert"), str(directory / "key")], web, front),
        ):
            process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stack.callback(_stop, process)
            _ready(process, port)
        proxy = _proxy(front)
        stack.callback(proxy.server_close)
        stack.callback(proxy.shutdown)
        address = f"http://127.0.0.1:{proxy.server_port}"
        expected_jobs = []
        for path, locale in (("/es/requester/assessment", "es-MX"), ("/requester/assessment", "en")):
            _wire_proof(front, directory / "cert", path, locale, commissioned)
            run_id = _prove(browser, address, path, locale, commissioned)
            if commissioned:
                expected_jobs.append((run_id, 42, locale))
                with closing(sqlite3.connect(directory / "synthetic.sqlite")) as connection:
                    jobs = connection.execute("SELECT run_id, actor, locale FROM fixture_jobs").fetchall()
                assert sorted(jobs) == sorted(expected_jobs), "expected_one_inert_job_per_intake"


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--backend":
        _backend(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        main()
