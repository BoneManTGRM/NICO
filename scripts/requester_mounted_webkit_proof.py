"""Loopback-only form proof against the locked Next build and real API router."""
from contextlib import ExitStack, closing
from http import HTTPStatus
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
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
from playwright.sync_api import expect, sync_playwright
import uvicorn

from nico.self_serve_candidate import runtime_mount
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA as STATE_SCHEMA
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA
from nico.self_serve_candidate.provider_download import VerifiedSession

_ORIGIN = "https://nico.front.test"
_CALLBACK = "/requester/self-serve/callback"
_PROVIDER = "https://github.com/login/oauth/authorize?"
_PREFILL = "/requester/self-serve/prefill"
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


def _wire_proof(front, cert, path, locale):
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
    issued = [c for c in cookies if c.startswith("__Host-nico_requester_prefill=")]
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


def _prove(browser, proxy, path, locale):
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
        assert page.goto(_ORIGIN + path).status == 200
        fields = page.locator("form input:not([type=checkbox])")
        box = page.get_by_role("checkbox")
        submit = page.locator("form button[type=submit]")
        repo, full_name = "Example/Fixture", "María Núñez"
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
        receipt = jar.get("__Host-nico_requester_prefill")
        assert receipt and receipt["secure"] and receipt["httpOnly"] and receipt["sameSite"] == "Strict", (
            "browser_prefill_cookie_not_accepted"
        )
        expect(fields.nth(0)).to_have_value(repo)
        expect(fields.nth(1)).to_have_value(full_name)
        expect(box).to_be_checked()
        assert page.evaluate("path => fetch(path, {cache: 'no-store'}).then(r => r.status)", _PREFILL) == 204
        print(f"Mounted requester form restored once in WebKit: {locale}", flush=True)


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
        with sync_playwright() as playwright:
            with playwright.webkit.launch() as browser:
                for path, locale in (("/es/requester/assessment", "es-MX"), ("/requester/assessment", "en")):
                    _wire_proof(front, directory / "cert", path, locale)
                    _prove(browser, address, path, locale)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--backend":
        _backend(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        main()
