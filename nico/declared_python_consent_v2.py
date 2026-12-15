"""Optional private host boundary. The action owns authorization and single-use binding."""

from base64 import b64encode, urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime
from hashlib import sha256
from html import escape
import json
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from nico.ordinary_review_sessions_v1 import require
from nico.ordinary_reviewer_callback_v1 import _HEADERS, _single


PATH = "/internal/ordinary-review/natural-source"
ENROLL = PATH + "/enroll"
ARCHIVED = object()  # Only after the private action reauthenticates the retained bytes.
_CONSENT = "sign-natural-source-only"
_REGISTER = "enroll-natural-source-only"
_MAX_POST = 65536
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
_SCRIPT = r"""
(() => {
  const button = document.querySelector("button");
  const status = document.querySelector("[role=status]");
  const {options, challenge, consent, path} = button.dataset;
  const enroll = path.endsWith("/enroll");
  const expires = Number(button.dataset.expires);
  const decode = s => Uint8Array.from(
    atob(s.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  function encode(buffer) {
    let bytes = "";
    for (const b of new Uint8Array(buffer)) bytes += String.fromCharCode(b);
    return btoa(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  async function capture() {
    const publicKey = JSON.parse(options);
    publicKey.challenge = decode(publicKey.challenge);
    if (enroll) {
      publicKey.user.id = decode(publicKey.user.id);
    } else {
      for (const item of publicKey.allowCredentials) item.id = decode(item.id);
    }
    const credential = enroll
      ? await navigator.credentials.create({publicKey})
      : await navigator.credentials.get({publicKey});
    const {id, rawId, type, response} = credential;
    const data = {clientDataJSON: encode(response.clientDataJSON)};
    if (enroll) {
      data.attestationObject = encode(response.attestationObject);
    } else {
      data.authenticatorData = encode(response.authenticatorData);
      data.signature = encode(response.signature);
      data.userHandle = response.userHandle == null ? null : encode(response.userHandle);
    }
    const original = JSON.stringify({id, rawId: encode(rawId), type, response: data});
    const proof = encode(new TextEncoder().encode(original));
    return JSON.stringify({challenge, consent, proof});
  }
  let body;
  let closed = false;
  function stop(reason) {
    closed = true;
    button.disabled = true;
    body = null;
    status.textContent = reason + (enroll
      ? " Ask the private operator to check enrollment before creating another passkey."
      : " Ask the private operator to recover the archived response before signing again.");
  }
  function isClosed() {
    if (!closed && !(Date.now() < expires)) stop("Submission window expired.");
    return closed;
  }
  if (!isClosed()) setTimeout(isClosed, expires - Date.now());
  button.addEventListener("click", async event => {
    if (!event.isTrusted || button.disabled || isClosed()) return;
    button.disabled = true;
    if (!body) {
      try {
        const captured = await capture();
        if (isClosed()) return;
        body = captured;
      } catch {
        if (!isClosed()) stop("Passkey step incomplete.");
        return;
      }
    }
    status.textContent = "Waiting for confirmation…";
    try {
      const result = await fetch(path, {
        method: "POST", mode: "same-origin", credentials: "same-origin",
        cache: "no-store", redirect: "error", headers: {"Content-Type": "application/json"}, body
      });
      if (result.status >= 500 || [408, 429].includes(result.status)) throw new Error();
      if (result.status !== 200) return stop("Submission could not be confirmed.");
      closed = true;
      body = null;
      status.textContent = enroll ? "Passkey enrolled. No source was signed." :
        "Natural source signed and archived privately.";
    } catch {
      if (isClosed()) return;
      status.textContent = "Confirmation unavailable. Retry sends the same response without another passkey prompt.";
      button.textContent = "Retry submission";
      button.disabled = false;
    }
  });
})();
"""
_SCRIPT_HASH = b64encode(sha256(_SCRIPT.encode()).digest()).decode("ascii")


def _page(title, content="", status=200, *, passkey=False):
    headers = {**_HEADERS, "X-Frame-Options": "DENY"}
    if content:
        # Preserve Origin on same-origin POST. The preview URL contains no data.
        headers["Referrer-Policy"] = "same-origin"
        headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; "
            f"style-src 'sha256-{_HASH}'")
        if passkey:
            headers["Content-Security-Policy"] += (
                f"; script-src 'sha256-{_SCRIPT_HASH}'; connect-src 'self'; form-action 'none'")
            content += f"<script>{_SCRIPT}</script>"
        else:
            headers["Content-Security-Policy"] += "; form-action 'self'"
    style = f"<style>{_STYLE}</style>" if content else ""
    body = ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title}</title>{style}<main><h1>{title}</h1>{content}</main></html>')
    return Response(body, status, headers=headers, media_type="text/html")


def _preview(fields, challenge, *, path=PATH, options=None):
    require(fields and re.fullmatch("[0-9a-f]{64}", challenge))
    facts = "".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in fields.items())
    title = "Review natural source"
    notice = ("I attest only to the exact natural source and witness shown above. "
              "My signature authorizes no freeze, holdout, release, activation or assessment.")
    label = "Sign natural source only"
    consent = _CONSENT
    if path == ENROLL:
        title = "Enroll a natural source passkey"
        notice = "Enrollment registers a passkey only. It signs no source and grants no authority."
        label = "Enroll passkey only"
        consent = _REGISTER
    content = f"<dl>{facts}</dl><p>{notice}</p>"
    if options is not None:
        expiry = fields["Expires" if path == ENROLL else "Consent expires"]
        expires_ms = int(datetime.fromisoformat(expiry).timestamp() * 1000)
        encoded = escape(json.dumps(options, allow_nan=False, separators=(",", ":")))
        return _page(title, content + f"""
            <button type="button" data-options="{encoded}" data-path="{path}"
            data-expires="{expires_ms}"
            data-challenge="{challenge}" data-consent="{consent}">{label}</button>
            <p role="status"></p><noscript>JavaScript is required for passkeys.</noscript>""",
                     passkey=True)
    require(path == PATH)
    return _page(title, content + f"""
        <form method="post" action="{PATH}" autocomplete="off">
        <input type="hidden" name="challenge" value="{challenge}">
        <button type="submit" name="consent" value="{_CONSENT}">Sign natural source only</button>
        </form>""")


async def _body(receive, size):
    body = bytearray()
    for _ in range(size + 1):
        event = await receive()
        require(event["type"] == "http.request")
        chunk = event.get("body", b"")
        require(len(body) + len(chunk) <= size)
        body.extend(chunk)
        if not event.get("more_body", False):
            require(len(body) == size)
            return body.decode("ascii")
    raise ValueError()


async def _challenge(receive):
    match = re.fullmatch(r"challenge=([0-9a-f]{64})&consent=" + _CONSENT,
                         await _body(receive, _SIZE))
    require(match)
    return match[1]


async def _submission(receive, length, path):
    require(re.fullmatch(rb"[1-9][0-9]{0,4}", length) and int(length) <= _MAX_POST)
    consent = _REGISTER if path == ENROLL else _CONSENT
    match = re.fullmatch(r'\{"challenge":"([0-9a-f]{64})","consent":"' + consent +
                         r'","proof":"([A-Za-z0-9_-]+)"\}', await _body(receive, int(length)))
    require(match)
    encoded = match[2].encode("ascii")
    proof = urlsafe_b64decode(encoded + b"=" * (-len(encoded) % 4))
    require(urlsafe_b64encode(proof).rstrip(b"=") == encoded)
    return match[1], proof


class ConsentBoundary:
    def __init__(self, app, *, action, enrollment=None):
        self.app = app
        require((action is None) != (enrollment is None))
        self.actions = {PATH: action} if action is not None else {ENROLL: enrollment}
        self.passkey = getattr(action if action is not None else enrollment, "passkey", False)
        require(type(self.passkey) is bool)
        if enrollment is not None:
            require(self.passkey)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "").rstrip("/")
        if scope["type"] != "http" or path not in self.actions:
            return await self.app(scope, receive, send)
        headers, query = scope.get("headers", ()), scope.get("query_string", b"")
        scope["headers"], scope["query_string"] = [], b""
        try:
            require(not query and not scope.get("root_path") and scope["scheme"] == "https"
                    and scope["path"] == path and scope["raw_path"] == path.encode())
            # Ignore unrelated proxy metadata. Only one Cookie header can
            # reach the release's local session validator.
            require(all(_single(headers, k) is None for k in (
                b"forwarded", b"transfer-encoding", b"content-encoding", b"x-http-method-override")))
            cookie = _single(headers, b"cookie")
            require(cookie)
            session = ((b"cookie", cookie),)
            action = self.actions[path]
            origin = action.origin.encode("ascii")
            fetch = self.passkey and scope["method"] == "POST"
            host = _single(headers, b"host")
            require(b"https://" + host == origin
                    and _single(headers, b"x-forwarded-host", host) == host
                    and _single(headers, b"x-forwarded-proto", b"https") == b"https"
                    and _single(headers, b"sec-fetch-mode") == (b"same-origin" if fetch else b"navigate")
                    and _single(headers, b"sec-fetch-dest") == (b"empty" if fetch else b"document")
                    and _single(headers, b"sec-fetch-user") in ((None,) if fetch else (None, b"?1")))
            site = _single(headers, b"sec-fetch-site")
            length = _single(headers, b"content-length", b"0")
            if scope["method"] == "GET":
                require(site in (b"none", b"same-origin") and length == b"0"
                        and _single(headers, b"content-type") is None
                        and _single(headers, b"origin", origin) == origin)
                preview = await run_in_threadpool(action.preview, session)
                if preview is ARCHIVED:
                    require(self.passkey and path == PATH)
                    response = _page("Natural source already signed and archived privately.")
                elif self.passkey:
                    fields, challenge, options = preview
                    require(isinstance(options, dict) and options)
                    response = _preview(fields, challenge, path=path, options=options)
                else:
                    fields, challenge = preview
                    response = _preview(fields, challenge)
            else:
                require(scope["method"] == "POST" and site == b"same-origin"
                        and _single(headers, b"referer") in (None, origin + path.encode())
                        and _single(headers, b"origin") == origin)
                if self.passkey:
                    require(_single(headers, b"content-type") == b"application/json")
                    args = await _submission(receive, length, path)
                else:
                    require(length == str(_SIZE).encode()
                            and _single(headers, b"content-type") == b"application/x-www-form-urlencoded")
                    args = (await _challenge(receive),)
                result = await run_in_threadpool(action.consent, session, *args)
                require(result is None)
                response = _page("Passkey enrolled. No source was signed." if path == ENROLL
                                 else "Natural source signed and archived privately.")
        except Exception:
            response = _page("Private review unavailable", status=403)
        await response(scope, receive, send)
