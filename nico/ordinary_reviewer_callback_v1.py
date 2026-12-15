"""Private browser return for the single, release-authorized NICO custodian.

Only that custodian can arm an operation. GET on the clean, approved callback
opens it in a browser. GET with the provider response consumes it. No HTTP
method chooses a role, supplies operator credentials, arms work or gets a
review handle. No requester router or session participates in this exchange.
"""
from base64 import b64encode
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from html import escape
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import parse_qsl, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from nico.self_serve_candidate.oauth_state import TOKEN, TTL_SECONDS
from scripts import ordinary_reviewer_enrollment_v1 as enrollment
from scripts import ordinary_reviewer_sessions_v1 as sessions
from scripts.ordinary_reviewer_identity_v1 import CLEAR_COOKIE, COOKIE


PATH = "/internal/ordinary-review/github-callback"
_HEADERS = {
    "Cache-Control": "private, no-store, max-age=0",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
}


def _response(status, content=b"", *, cookie=CLEAR_COOKIE, attachment=False):
    headers = {**_HEADERS, "Set-Cookie": cookie}
    if attachment:
        headers["Content-Disposition"] = 'attachment; filename="review.json"'
    return Response(content, status, headers=headers,
                    media_type="application/octet-stream" if attachment else "text/html")


class _Completion:
    """Held only by the private operator. The browser cannot retrieve it."""
    def __init__(self):
        self._handle = None
        self._lock = Lock()

    def __reduce_ex__(self, protocol):
        raise TypeError("private_review_completion_not_serializable")

    def take(self):
        with self._lock:
            handle, self._handle = self._handle, None
        require(handle is not None, "private_review_login_incomplete")
        return handle


@dataclass(slots=True, repr=False)
class _Pending:
    deadline: float
    slot: str | None = None
    token: str | None = None
    proof: bytes | None = None
    completion: _Completion | None = None
    receipt: str | None = None
    reviewer: object = None
    binding: bytes | None = None
    predecessor: tuple | None = None
    consuming: bool = False
    challenge: enrollment._Challenge | None = None
    decisions: Path | None = None
    recipient: object = None
    natural: bool = False
    natural_cookie: str | None = None

    def __reduce_ex__(self, protocol):
        raise TypeError("private_review_operation_not_serializable")


def _cookie(headers):
    values = []
    for name, raw in headers:
        if name.lower() == b"cookie":
            for part in raw.decode("ascii").split(";"):
                key, _, value = part.strip().partition("=")
                if key == COOKIE:
                    values.append(value)
    require(len(values) == 1 and TOKEN.fullmatch(values[0]))
    return values[0]


def _single(headers, name, default=None):
    values = [v for k, v in headers if k.lower() == name]
    require(len(values) <= 1)
    return values[0] if values else default


class PrivateBrowser:
    """A bounded rendezvous on the same worker that owns both named sessions."""

    def __init__(self, host):
        self.host = host
        self._lock = Lock()
        self._pending = None
        self._stopped = False
        self.natural = None
        self._authority = urlsplit(host.release.redirect).netloc.encode("ascii")

    def _discard(self):
        item, self._pending = self._pending, None
        if item is not None and item.challenge is not None:
            item.challenge.revoke()
        if item is not None and item.binding is not None:
            # Also retire the PKCE record on cancellation or provider errors
            # which do not include a valid code. No requester row is affected.
            with self.host.pending._transaction() as cur:
                cur.execute("""DELETE FROM nico_self_serve_oauth_pending
                               WHERE redirect_uri=%s AND browser_hash=%s""",
                            (self.host.release.redirect, item.binding))

    def _arm(self, item):
        self.host._check()
        with self._lock:
            require(not self._stopped, "private_review_stopped")
            require(self._pending is None or monotonic() >= self._pending.deadline,
                    "private_review_browser_busy")
            self._discard()
            self._pending = item

    def arm_login(self, *, slot, token, credential, natural=False):
        """Check the existing operator permission here. Never send it to the browser."""
        require(slot in sessions._SLOTS)
        require(type(natural) is bool and (not natural or (slot == "owner" and self.natural is not None)))
        if self.host.natural_profile is not None:
            require(natural == (slot == "owner") and self.natural is not None)
        _, proof, _ = enrollment._permission(token, credential, owner=slot == "owner")
        with db.locked(self.host.store) as cur:
            prior = self.host.predecessor(cur, slot)
        completion = _Completion()
        self._arm(_Pending(monotonic() + TTL_SECONDS, slot, token, proof, completion,
                           predecessor=prior, natural=natural))
        return completion

    def arm_delivery(self, receipt):
        require(self.host.natural_profile is None and enrollment.valid_digest(receipt))
        with db.locked(self.host.store) as cur:
            pair = self.host._pair()
            self.host._live(cur, pair)
        self._arm(_Pending(monotonic() + TTL_SECONDS, receipt=receipt, reviewer=pair[1].handle))

    def arm_conformance(self, challenge, *, decisions: Path):
        """In-process only. Bind a fresh reviewer return to this exact reveal."""
        self.host._check()
        require(self.host.natural_profile is None and self.host.app.state.ordinary_review_browser is self
                and type(challenge) is enrollment._Challenge
                and challenge.app is self.host.app and challenge.store is self.host.store
                and challenge.pins is self.host.pins and challenge.purpose == enrollment.binding.PURPOSE
                and enrollment.valid_digest(challenge.access.decisions_sha256)
                and isinstance(decisions, Path) and decisions.is_absolute()
                and enrollment.private_review_preflight(self.host.app) == "case_and_live_standing_required")
        reviewer = self.host._pair()[1]
        credential = sessions._configured_credential(self.host.release.reviewer.authority)
        stamp, _ = challenge._recheck(reviewer.operator, credential)
        # Domain-separated one-use OAuth key. No decision, signature, path
        # or case identifier travels in the browser or to the provider.
        key = sha256(b"nico.conformance-screen.v1\0" + challenge.nonce.encode("ascii")
                     + enrollment._review_scope(challenge.access).encode("ascii")).hexdigest()
        self._arm(_Pending(min(monotonic() + TTL_SECONDS, reviewer.deadline),
                           receipt=key, reviewer=reviewer.handle, challenge=challenge,
                           decisions=decisions, predecessor=stamp))

    def _conformance(self, item, callback):
        from scripts import ordinary_architecture_conformance_v1 as conformance
        from scripts.ordinary_conformance_screen_v1 import STYLE

        recipient = self.host.identity.finish(receipt=item.receipt, **callback)
        require(recipient.actor_id == self.host.release.reviewer.github_id)
        with self._lock:
            require(self._pending is item and item.consuming and monotonic() < item.deadline
                    and item.recipient is None)
            item.recipient = recipient
        reviewer = self.host._pair()[1]
        credential = sessions._configured_credential(self.host.release.reviewer.authority)
        content = conformance.preview_conformance(item, recipient=recipient,
                                                  token=reviewer.operator, credential=credential)
        self.host._check()
        response = _response(200, content)
        style = b64encode(sha256(STYLE.encode("utf-8")).digest()).decode("ascii")
        response.headers["Content-Security-Policy"] += f"; style-src 'sha256-{style}'"
        return response

    def check_conformance(self, item, recipient):
        """Only this callback's consumed OAuth exchange may start a protected read."""
        with self._lock:
            require(self._pending is item and type(item) is _Pending
                    and item.consuming and monotonic() < item.deadline
                    and item.recipient is recipient and recipient is not None)

    def stop(self):
        with self._lock:
            self._stopped = True
            if self._pending is not None and self._pending.challenge is not None:
                self._pending.challenge.revoke()
            self._pending = None

    def cancel(self):
        with self._lock:
            self._discard()

    def prune(self):
        with self._lock:
            if self._pending is not None and monotonic() >= self._pending.deadline:
                self._discard()

    @contextmanager
    def finalizing(self, item):
        # Provider exchange is interruptible. From here through PostgreSQL
        # commit, cancellation is ordered with the single in-flight operation.
        with self._lock:
            require(self._pending is item and item.consuming and monotonic() < item.deadline)
            yield
            # State consumption preceded provider exchange. Release the slot
            # without any more SQL after the final transaction commits.
            self._pending = None

    def _start(self):
        with self._lock:
            item = self._pending
            require(item is not None and item.binding is None and monotonic() < item.deadline)
            try:
                start = (self.host.begin_sign_in(item.slot) if item.slot else
                         self.host.begin_delivery(item.receipt))
                binding = _cookie([(b"cookie", start.cookie.split(";", 1)[0].encode("ascii"))])
                item.binding = sha256(binding.encode("ascii")).digest()
                self.host._check()
                require(monotonic() < item.deadline)
                # Direct provider navigation. Never put OAuth parameters into
                # a NICO Location, return URL, access log or completion page.
                body = ('<!doctype html><title>Private NICO review</title>'
                        '<a rel="noreferrer noopener" href="' + escape(start.location, quote=True)
                        + '">Continue to GitHub</a>')
                return _response(200, body, cookie=start.cookie)
            except Exception:
                self._discard()
                raise

    def _complete(self, query, binding):
        with self._lock:
            item = self._pending
            require(item is not None and item.binding is not None
                    and compare_digest(item.binding, sha256(binding.encode("ascii")).digest()))
            require(not item.consuming)
            item.consuming = True
        try:
            return self._finish(item, query, binding)
        except Exception:
            with self._lock:
                if self._pending is item:
                    self._discard()
            raise

    def rejected(self, headers):
        # A request denied before query parsing must not leave a usable
        # challenge in that browser. Never cancel a different browser's flow.
        binding = sha256(_cookie(headers).encode("ascii")).digest()
        with self._lock:
            item = self._pending
            if (item is not None and not item.consuming and item.binding is not None
                    and compare_digest(item.binding, binding)):
                self._discard()

    def _finish(self, item, query, binding):
        require(monotonic() < item.deadline and len(query) <= 2048)
        fields = parse_qsl(query.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                           encoding="ascii", errors="strict", max_num_fields=2)
        require(len(fields) == 2 and {key for key, _ in fields} == {"code", "state"})
        values = dict(fields)
        callback = dict(codes=[values["code"]], states=[values["state"]], binding_cookies=[binding])
        if item.slot:
            member = getattr(self.host.release, item.slot)
            credential = sessions._configured_credential(member.authority)
            _, proof, _ = enrollment._permission(item.token, credential, owner=item.slot == "owner")
            require(compare_digest(proof, item.proof))
            handle = self.host.sign_in(**callback, operation=item, token=item.token,
                                       credential=credential)
            response = _response(204)
            if item.natural:
                require(item.slot == "owner" and item.natural_cookie is not None)
                response.headers.append("set-cookie", item.natural_cookie)
                item.natural_cookie = None
            with item.completion._lock:
                item.completion._handle = handle
            return response
        with self.host.reviewing(item.reviewer):
            if item.challenge is not None:
                return self._conformance(item, callback)
            content = self.host.receive(operation=item, **callback)
        self.host._check()
        return _response(200, content, attachment=True)

    def respond(self, method, scheme, raw_path, root, headers, query):
        self.host._check()
        require(method == "GET" and scheme == "https" and raw_path == PATH.encode("ascii")
                and not root and _single(headers, b"host") == self._authority
                and _single(headers, b"x-forwarded-host", self._authority) == self._authority
                and _single(headers, b"x-forwarded-proto", b"https") == b"https"
                and _single(headers, b"forwarded") is None
                and _single(headers, b"content-length", b"0") == b"0"
                and _single(headers, b"transfer-encoding") is None)
        if query:
            return self._complete(query, _cookie(headers))
        # A fresh top-level navigation from the private host, never prefetch.
        require(_single(headers, b"sec-fetch-site") in (b"none", b"same-origin")
                and _single(headers, b"sec-fetch-mode") == b"navigate"
                and _single(headers, b"sec-fetch-dest") == b"document"
                and _single(headers, b"sec-fetch-user") == b"?1")
        return self._start()


class CallbackBoundary:
    """Outer ASGI boundary. Never invoke request parsing, logging or redirects for this path."""

    def __init__(self, app, *, browser):
        self.app, self.browser = app, browser

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").rstrip("/") != PATH:
            return await self.app(scope, receive, send)
        # Do this before a failure can reach the application exception middleware.
        headers, query = scope.get("headers", ()), scope.get("query_string", b"")
        scope["query_string"], scope["headers"] = b"", []
        try:
            response = await run_in_threadpool(
                self.browser.respond, scope["method"], scope["scheme"], scope.get("raw_path"),
                scope.get("root_path"), headers, query)
        except Exception:
            with suppress(Exception):
                await run_in_threadpool(self.browser.rejected, headers)
            response = _response(403)
        await response(scope, receive, send)
