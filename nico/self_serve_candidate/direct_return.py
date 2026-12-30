"""One-use launch and completion records for first-party Railway OAuth."""
from base64 import b64decode, b64encode
from hashlib import sha256
import hmac
import json
import os
import re
from secrets import token_urlsafe
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.responses import JSONResponse, RedirectResponse

from .oauth_callback import ResumedIntake, begin_authorization, clear_binding_cookie
from .oauth_state import Pending, TOKEN, TTL_SECONDS
from .oauth_state_store import SqlOAuthStateStore
from .pending_intake import PendingIntake, decode_pending, encode_pending
from .provider_download import VerifiedSession


PREFIX = "/requester/self-serve/"
CALLBACK = PREFIX + "railway-callback"
COMPLETE = PREFIX + "complete"
PROTOCOL = "direct-return-v1"
COOKIE = "__Host-nico_requester_completion"
PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


def approved_origins(front, backend):
    if front == "https://app.nicoaudit.com":
        return backend == "https://nico-production-690a.up.railway.app"
    return (not os.getenv("RAILWAY_PROJECT_ID") and front == "https://nico.front.test"
            and backend == "https://nico.back.test")


def backend_request(request, backend):
    return (request.scope.get("scheme") == "https"
            and request.headers.getlist("host") == [urlsplit(backend).netloc])


class DirectReturn(SqlOAuthStateStore):
    """Use the existing expiring state table. Encrypt sensitive values before insertion."""
    def __init__(self, connect, *, dialect, front, backend, client_id, secret, clock, pilot=False, admission=None):
        super().__init__(connect, dialect=dialect)
        self.same_origin = admission is not None
        if self.same_origin:
            from .requester_origin import Admission
            if (type(admission) is not Admission or not admission.current() or pilot
                    or front != backend or front != admission.origin):
                raise ValueError("unapproved requester origins")
        elif not approved_origins(front, backend):
            raise ValueError("unapproved requester origins")
        self.front, self.backend = front, backend
        self.clock = clock
        prefix = "/internal/requester-pilot/self-serve/" if pilot else PREFIX
        self.start_url = self.backend + prefix + "railway-start"
        self.callback = self.backend + prefix + "railway-callback"
        self.context = "\n".join((PROTOCOL, self.front, self.callback, client_id))
        self.cipher = AESGCM(hmac.digest(secret.encode("ascii"), self.context.encode(), "sha256"))

    def _key(self, step, handle):
        if not isinstance(handle, str) or not TOKEN.fullmatch(handle):
            raise ValueError("invalid continuation")
        return sha256((self.context + "\n" + step + "\n" + handle).encode()).digest()

    def _binding(self, step, key):
        return self.context.encode() + b"\0" + step.encode() + b"\0" + key

    def _put(self, step, key, fields, expires):
        binding = self._binding(step, key)
        nonce = os.urandom(12)
        payload = json.dumps([expires, fields], separators=(",", ":")).encode()
        ciphertext = self.cipher.encrypt(nonce, payload, binding)
        with self._transaction() as cur:
            cur.execute(("INSERT INTO nico_self_serve_oauth_pending "
                         "(state_hash,browser_hash,redirect_uri,expires_at,verifier,intake_json) "
                         "VALUES (?,?,?,?,?,?)").replace("?", self._p),
                        (key, sha256(binding).digest(), self.start_url, expires,
                         PROTOCOL, b64encode(nonce + ciphertext).decode()))

    def _take(self, step, handle):
        key = self._key(step, handle)
        binding = self._binding(step, key)
        with self._transaction() as cur:
            cur.execute(("DELETE FROM nico_self_serve_oauth_pending WHERE state_hash=? AND browser_hash=? "
                         "AND redirect_uri=? AND expires_at>? AND verifier=? RETURNING intake_json, expires_at")
                        .replace("?", self._p), (key, sha256(binding).digest(), self.start_url, self.clock(), PROTOCOL))
            row = cur.fetchone()
        if row is None:
            raise ValueError("continuation unavailable")
        encrypted = b64decode(row[0], validate=True)
        expires, fields = json.loads(self.cipher.decrypt(encrypted[:12], encrypted[12:], binding))
        if expires != row[1] or self.clock() >= expires:
            raise ValueError("continuation expired")
        return fields, expires

    def prepare(self, intake):
        launch, finish = token_urlsafe(32), token_urlsafe(32)
        self._put("launch", self._key("launch", launch),
                  [encode_pending(intake), self._key("complete", finish).hex()], self.clock() + TTL_SECONDS)
        payload = {"protocol": PROTOCOL, "launch": launch}
        if self.same_origin:
            payload["action"] = self.start_url
        response = JSONResponse(payload, headers=PRIVATE)
        response.set_cookie(COOKIE, finish, max_age=TTL_SECONDS, secure=True, httponly=True, samesite="lax")
        return response

    def launch(self, handle, deps):
        (draft, finish_key), _ = self._take("launch", handle)
        start = begin_authorization(deps.flow, client_id=deps.client_id, intake=decode_pending(draft),
                                    return_key=finish_key)
        return RedirectResponse(start.location, status_code=303, headers={**PRIVATE, "Set-Cookie": start.cookie})

    def receive(self, request, bindings, deps):
        query = request.query_params
        if (set(query) != {"code", "state"} or len(query.multi_items()) != 2 or len(bindings) != 1
                or not re.fullmatch(r"[A-Za-z0-9._~-]{1,256}", query["code"])):
            raise ValueError("invalid callback")
        pending = deps.flow.consume(state=query["state"], trusted_browser_binding=bindings[0])
        if pending is None or pending.return_key is None or pending.intake is None:
            raise ValueError("invalid callback")
        expires = min(pending.expires_at, self.clock() + 60)
        self._put("complete", bytes.fromhex(pending.return_key),
                  [query["code"], pending.verifier, encode_pending(pending.intake)], expires)
        return RedirectResponse(self.front + COMPLETE, status_code=303,
                                headers={**PRIVATE, "Set-Cookie": clear_binding_cookie()})

    def redeem(self, handle, deps):
        (code, verifier, draft), expires = self._take("complete", handle)
        intake = decode_pending(draft)
        pending = Pending(b"", deps.flow.registered_callback, expires, verifier, intake)
        session = deps.exchange(code, pending)
        if (type(session) is not VerifiedSession or type(session.actor_id) is not int or session.actor_id <= 0
                or type(session.token) is not str or not session.token or intake is None):
            raise ValueError("sign in unavailable")
        if type(intake) is PendingIntake:
            intake = intake.with_current_terms(deps.terms_revision())
        return ResumedIntake(session, intake)
