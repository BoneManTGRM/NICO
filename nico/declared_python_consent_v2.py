"""Optional private host boundary. The action owns authorization and single-use binding."""

from base64 import b64encode
from hashlib import sha256
from html import escape
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from nico.ordinary_review_sessions_v1 import require
from nico.ordinary_reviewer_callback_v1 import _HEADERS, _single


PATH = "/internal/ordinary-review/natural-source"
_CONSENT = "sign-natural-source-only"
_SIZE = len("challenge=") + 64 + len("&consent=" + _CONSENT)
_STYLE = """
html{font:100%/1.5 system-ui,sans-serif;background:#f2f5f8;color:#182838;overflow-wrap:anywhere}
main{max-width:40rem;margin:auto;padding:1rem}
h1{font-size:1.5rem}
dt{font-weight:600;color:#15575b}
dd{margin:0 0 1rem;white-space:pre-wrap;font:1rem/1.5 monospace}
button{width:100%;padding:1rem;background:#15575b;color:white;border:0;border-radius:.5rem;font:inherit}
"""
_HASH = b64encode(sha256(_STYLE.encode()).digest()).decode("ascii")


def _page(title, content="", status=200):
    headers = {**_HEADERS, "X-Frame-Options": "DENY"}
    if content:
        # Preserve Origin on same-origin POST. The preview URL contains no data.
        headers["Referrer-Policy"] = "same-origin"
        headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
            f"form-action 'self'; style-src 'sha256-{_HASH}'")
    style = f"<style>{_STYLE}</style>" if content else ""
    body = ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title}</title>{style}<main><h1>{title}</h1>{content}</main></html>')
    return Response(body, status, headers=headers, media_type="text/html")


def _preview(fields, challenge):
    require(fields and re.fullmatch("[0-9a-f]{64}", challenge))
    facts = "".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in fields.items())
    return _page("Review natural source", f"""
        <dl>{facts}</dl>
        <p>I attest only to the exact natural source and witness shown above.
        My signature authorizes no freeze, holdout, release, activation or assessment.</p>
        <form method="post" action="{PATH}" autocomplete="off">
        <input type="hidden" name="challenge" value="{challenge}">
        <button type="submit" name="consent" value="{_CONSENT}">Sign natural source only</button>
        </form>""")


async def _challenge(receive):
    body = bytearray()
    for _ in range(_SIZE + 1):
        event = await receive()
        require(event["type"] == "http.request")
        chunk = event.get("body", b"")
        require(len(body) + len(chunk) <= _SIZE)
        body.extend(chunk)
        if not event.get("more_body", False):
            match = re.fullmatch(r"challenge=([0-9a-f]{64})&consent=" + _CONSENT, body.decode("ascii"))
            require(match)
            return match[1]
    raise ValueError()


class ConsentBoundary:
    def __init__(self, app, *, action):
        self.app, self.action = app, action

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").rstrip("/") != PATH:
            return await self.app(scope, receive, send)
        headers, query = scope.get("headers", ()), scope.get("query_string", b"")
        scope["headers"], scope["query_string"] = [], b""
        try:
            require(not query and not scope.get("root_path") and scope["scheme"] == "https"
                    and scope["path"] == PATH and scope["raw_path"] == PATH.encode())
            # Ignore unrelated proxy metadata. Only one Cookie header can
            # reach the release's local session validator.
            require(all(_single(headers, k) is None for k in (
                b"forwarded", b"transfer-encoding", b"content-encoding", b"x-http-method-override")))
            cookie = _single(headers, b"cookie")
            require(cookie)
            session = ((b"cookie", cookie),)
            origin = self.action.origin.encode("ascii")
            host = _single(headers, b"host")
            require(b"https://" + host == origin
                    and _single(headers, b"x-forwarded-host", host) == host
                    and _single(headers, b"x-forwarded-proto", b"https") == b"https"
                    and _single(headers, b"sec-fetch-mode") == b"navigate"
                    and _single(headers, b"sec-fetch-dest") == b"document"
                    and _single(headers, b"sec-fetch-user") in (None, b"?1"))
            site = _single(headers, b"sec-fetch-site")
            length = _single(headers, b"content-length", b"0")
            if scope["method"] == "GET":
                require(site in (b"none", b"same-origin") and length == b"0"
                        and _single(headers, b"content-type") is None
                        and _single(headers, b"origin", origin) == origin)
                fields, challenge = await run_in_threadpool(self.action.preview, session)
                response = _preview(fields, challenge)
            else:
                require(scope["method"] == "POST" and site == b"same-origin"
                        and _single(headers, b"referer") in (None, origin + PATH.encode())
                        and _single(headers, b"origin") == origin and length == str(_SIZE).encode()
                        and _single(headers, b"content-type") == b"application/x-www-form-urlencoded")
                challenge = await _challenge(receive)
                result = await run_in_threadpool(self.action.consent, session, challenge)
                require(result is None)
                response = _page("Natural source signed and archived privately.")
        except Exception:
            response = _page("Private review unavailable", status=403)
        await response(scope, receive, send)
