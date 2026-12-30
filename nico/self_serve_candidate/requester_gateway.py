"""Dedicated outer ASGI boundary. Only the fixed requester operations may cross the process boundary."""
from html import escape
import json
import os
import re
import time

from starlette.responses import HTMLResponse, Response

from .direct_return import CALLBACK, COMPLETE, COOKIE, PREFIX, PROTOCOL
from .oauth_state import TTL_SECONDS
from .prefill_store import PREFILL_TTL_SECONDS
from .requester_origin import authorized, checked_script

_PAGES = {"/requester/assessment": "en", "/es/requester/assessment": "es-MX"}
_JS = "/requester/client.js"
_START = PREFIX + "railway-start"
_SESSION = "__Host-nico_requester_session"
_BINDING = "__Host-nico_requester_oauth"
_POST = {"sign-in", "recover", "accept", "progress", "download", "railway-start"}
_GET = {"railway-callback", "complete", "prefill"}
_SECURITY = {
    b"cache-control": b"private, no-store",
    b"referrer-policy": b"no-referrer",
    b"x-content-type-options": b"nosniff",
    b"cross-origin-resource-policy": b"same-origin",
    b"content-security-policy": (
        b"default-src 'none'; script-src 'self'; connect-src 'self'; "
        b"form-action 'self' https://github.com/login/oauth/authorize; "
        b"base-uri 'none'; frame-ancestors 'none'; object-src 'none'"
    ),
}


def _page(admission, locale, progress=""):
    # Origin, terms and locale use closed alphabets. No query or bearer data.
    return HTMLResponse(
        f'<!doctype html><html lang="{locale}" data-origin="{admission.origin}" '
        f'data-terms="{admission.terms}"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>NICO</title><nav><a href="/requester/assessment">English</a> '
        '<a href="/es/requester/assessment">Español</a></nav>'
        f'<main id="requester" data-progress="{escape(progress, quote=True)}"></main>'
        f'<script defer src="{_JS}"></script></html>'
    )


def progress_page(response):
    # The transport validates this projection again before consuming it once.
    admission = authorized()
    locale = response.headers["content-language"]
    value = json.loads(response.body)
    fields = {"run_id", "status", "completed_stages", "total_stages", "available_locales"}
    if admission is None or locale not in _PAGES.values() or set(value) != fields:
        raise ValueError("unavailable")
    page = _page(admission, locale, json.dumps(value, allow_nan=False))
    for cookie in response.headers.getlist("set-cookie"):
        page.headers.append("set-cookie", cookie)
    return page


def _headers(scope, admission, step):
    headers = {}
    for key, value in scope["headers"]:
        key = key.lower()
        if key.startswith((b"x-forwarded-", b"x-nico-")) or key in (
                b"forwarded", b"x-real-ip", b"transfer-encoding", b"content-encoding"):
            raise ValueError
        if key in {b"host", b"origin", b"cookie", b"sec-fetch-site", b"content-type", b"content-length"}:
            if key in headers:
                raise ValueError
            headers[key] = value
    origin = admission.origin.encode("ascii")
    if headers.get(b"host") != origin[8:] or headers.get(b"origin", origin) != origin:
        raise ValueError
    if scope["method"] == "POST" and b"origin" not in headers:
        raise ValueError
    if scope["method"] == "GET" and headers.get(b"content-length", b"0") != b"0":
        raise ValueError
    if step in _POST | {"prefill"} and headers.get(b"sec-fetch-site", b"same-origin") != b"same-origin":
        raise ValueError
    names = {"railway-callback": {_BINDING}, "complete": {_SESSION, COOKIE},
             "railway-start": set(), "": set()}.get(step, {_SESSION})
    selected = {}
    for item in headers.pop(b"cookie", b"").decode("ascii").split(";"):
        name, _, value = item.strip().partition("=")
        if name in names:
            if name in selected or not re.fullmatch("[A-Za-z0-9_-]{43}", value):
                raise ValueError
            selected[name] = value
    if selected:
        headers[b"cookie"] = "; ".join(k+"="+v for k, v in selected.items()).encode("ascii")
    if step == "complete":
        headers[b"origin"] = origin
    if step and step not in ("railway-callback", "railway-start"):
        headers[b"x-nico-requester-protocol"] = PROTOCOL.encode("ascii")
    return list(headers.items())


# Secure cookies are shared across HTTPS ports. The signer must attest
# exclusive host custody including delivery delay and the cookie retirement
# tail. Max-Age starts at browser receipt, which this process cannot observe.
_ISSUANCE = {
    PREFIX + "sign-in": (COOKIE, TTL_SECONDS),
    PREFIX + "recover": (COOKIE, TTL_SECONDS),
    _START: (_BINDING, TTL_SECONDS),
    COMPLETE: (_SESSION, PREFILL_TTL_SECONDS),
}


def _cookie(value, path, admission, seen):
    pair, *attributes = value.decode("ascii").split(";")
    name, sep, token = pair.partition("=")
    if not sep or name in seen:
        raise ValueError
    seen.add(name)
    if token:
        expected, lifetime = _ISSUANCE[path]
        if (name != expected or not re.fullmatch("[A-Za-z0-9_-]{43}", token)
                or not admission.current() or time.time() + lifetime >= admission.expires):
            raise ValueError
    else:
        if (path, name) not in ((COMPLETE, COOKIE), (CALLBACK, _BINDING)):
            raise ValueError
        lifetime = 0
    site = "strict" if name == _SESSION else "lax"
    required = {"path=/", "secure", "httponly", f"samesite={site}", f"max-age={lifetime}"}
    if len(attributes) != len(required) or {a.strip().lower() for a in attributes} != required:
        raise ValueError


def _outgoing(event, path, admission):
    headers = []
    locations = []
    seen = set()
    for key, value in event["headers"]:
        key = key.lower()
        if key == b"location":
            locations.append(value.decode("ascii"))
        if key == b"set-cookie":
            _cookie(value, path, admission, seen)
        if key in {b"location", b"content-type", b"content-length", b"content-disposition",
                   b"content-language", b"set-cookie"}:
            headers.append((key, value))
    if locations or 300 <= event["status"] < 400:
        if event["status"] != 303 or len(locations) != 1:
            raise ValueError
        target = locations[0]
        if not ((path == _START and target.startswith("https://github.com/login/oauth/authorize?"))
                or (path == CALLBACK and target == admission.origin + COMPLETE)
                or (path == COMPLETE and target in _PAGES)):
            raise ValueError
    security = _SECURITY.copy()
    if path in _PAGES:
        # Keep the form POST Origin; no referrer ever leaves this host.
        security[b"referrer-policy"] = b"same-origin"
    return {**event, "headers": headers + list(security.items())}


def dedicated_requester(app, install, *, channel=None):
    admission = authorized()
    if (admission is None or getattr(app.state, "requester_prefill_enabled", False)
            or os.getenv("NICO_REQUESTER_BOOT_RECEIPT") != admission.receipt_hash):
        raise RuntimeError("dedicated requester unavailable")
    script = checked_script(admission)
    if channel is None:
        app.state.requester_tls_admission = admission
        install(app)
        if not app.state.requester_reports_enabled:
            raise RuntimeError("dedicated requester unavailable")
    else:
        from .requester_wire import Client, TLS
        if type(channel) is not Client or install is not None or channel.epoch.admission != admission:
            raise RuntimeError("dedicated requester unavailable")
        channel.epoch.current(TLS)

    async def gateway(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        started = False
        path = scope.get("path", "")

        async def secure(event):
            nonlocal started
            # Provider checks and private PDF preparation can outlive the
            # original admission. Recheck before headers and each body chunk.
            if channel is not None:
                channel.epoch.current(TLS)
            if not admission.current():
                raise ValueError
            if event["type"] == "http.response.start":
                event = _outgoing(event, path, admission)
                started = True
            await send(event)

        try:
            if (scope["type"] != "http" or scope.get("scheme") != "https"
                    or scope["server"][1] != admission.listener_port or not admission.current()
                    or scope.get("root_path") or scope.get("raw_path") != path.encode("ascii")
                    or (path != CALLBACK and scope.get("query_string"))):
                raise ValueError
            # Do not begin a stateful handoff without full issuance coverage.
            if channel is not None:
                channel.epoch.current(TLS)
                if path in _ISSUANCE and (time.clock_gettime(time.CLOCK_BOOTTIME)
                        + _ISSUANCE[path][1] >= channel.epoch.deadline):
                    raise ValueError
            if path in _ISSUANCE and time.time() + _ISSUANCE[path][1] >= admission.expires:
                raise ValueError
            step = path[len(PREFIX):] if path.startswith(PREFIX) else ""
            method = "POST" if step in _POST else "GET"
            if scope.get("method") != method:
                raise ValueError
            headers = _headers(scope, admission, step)
            if path in _PAGES:
                return await _page(admission, _PAGES[path])(scope, receive, secure)
            if path == _JS:
                return await Response(script, media_type="text/javascript")(scope, receive, secure)
            if step not in _GET | _POST:
                raise ValueError
            if channel is not None:
                return await channel.call(step, headers, scope.get("query_string", b""), receive, secure)
            route = path if path in (_START, CALLBACK) else PREFIX + "direct-v1/" + step
            inner = {**scope, "path": route, "raw_path": route.encode("ascii"),
                     "headers": headers, "method": "POST" if path == COMPLETE else method,
                     "nico.requester": admission}
            return await app(inner, receive, secure)
        except Exception:
            # Never echo the incoming URL, query, cookies or exception text.
            if not started:
                # The denial must still work after withdrawal. Send only
                # fixed headers and an empty body, never the rejected event.
                denial = Response(status_code=404)
                denial.raw_headers.extend(_SECURITY.items())
                return await denial(scope, receive, send)
            raise RuntimeError("requester response interrupted") from None

    return gateway
