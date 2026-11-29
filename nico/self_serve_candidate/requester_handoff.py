"""Short-lived requester credential for accepting a single pinned ordinary intake."""
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import hmac
from secrets import compare_digest, token_urlsafe
from threading import Lock

from fastapi.responses import JSONResponse, RedirectResponse

from .github_target import VerifiedTarget
from .intake_binding import verified_request_digest
from .oauth_state import TOKEN
from .pending_intake import PendingIntake
from .prefill_store import PREFILL_TTL_SECONDS, SqlRequesterPrefill
from .provider_download import VerifiedSession
from .run_identity import new_requester_run_id

_COOKIE = "__Host-nico_requester_session"
_MAX_ACTIVE_SESSIONS = 512


def _session_key(value):
    return sha256(b"nico requester handoff session\0" + value.encode("ascii")).digest()


def _key(request):
    values = []
    for header in request.headers.getlist("cookie"):
        for part in header.split(";"):
            name, _, value = part.strip().partition("=")
            if name == _COOKIE:
                values.append(value)
    if len(values) == 1 and TOKEN.fullmatch(values[0]):
        return _session_key(values[0])
    return None


@dataclass(repr=False)
class _Attempt:
    session: VerifiedSession
    intake: PendingIntake
    target: VerifiedTarget
    expires_at: float
    run_id: str | None
    handoff_id: str = field(default_factory=lambda: token_urlsafe(32))
    accepted: bool = False
    lock: Lock = field(default_factory=Lock)


class OrdinaryRequesterHandoff:
    """Keep OAuth tokens only in memory. A restart or different worker fails closed.

    The ordinary engine owns durable reservations. The session's immutable run ID
    is allocated before any dispatch and reused even when a job response is lost.
    """
    def __init__(self, *, resolve_target, accept, clock, key: bytes, store: SqlRequesterPrefill):
        if type(key) is not bytes or len(key) < 32:
            raise ValueError("invalid requester handoff key")
        self._key = key
        self._store = store
        self._resolve = resolve_target
        self._accept = accept
        self._clock = clock
        self._attempts = {}
        self._guard = Lock()

    def prune_expired(self):
        with self._guard:
            now = self._clock()
            expired = [key for key, attempt in self._attempts.items() if attempt.expires_at <= now]
            for key in expired:
                del self._attempts[key]

    def _current(self, key):
        with self._guard:
            attempt = self._attempts.get(key)
            return attempt if attempt and self._clock() < attempt.expires_at else None

    def rotate(self, request):
        key = _key(request)
        if key is None:
            return
        self._store.revoke_session(key)
        old = self._current(key)
        if old is not None:
            with old.lock, self._guard:
                self._attempts.pop(key, None)

    def issue(self, resumed):
        target = self._resolve(resumed.session, resumed.intake)
        if target is None or target.standing.actor_id != resumed.session.actor_id:
            return JSONResponse({"reason": "requester_authority_required"}, status_code=403)
        self.prune_expired()
        handle = token_urlsafe(32)
        key = _session_key(handle)
        intake = resumed.intake
        run_id = None
        if intake.permission_attested:
            intent = verified_request_digest(
                authority=target.standing, source_commit=target.commit,
                full_name=intake.full_name, permission_attested=True, terms_revision=intake.terms_shown,
            )
            message = (intent + "/" + intake.locale).encode("ascii")
            run_id = new_requester_run_id(hmac.digest(self._key, message, "sha256"))
        with self._guard:
            if len(self._attempts) >= _MAX_ACTIVE_SESSIONS or key in self._attempts:
                return JSONResponse({"reason": "handoff_unavailable"}, status_code=503)
            self._store.mark_session(key=key, actor_id=resumed.session.actor_id)
            self._attempts[key] = _Attempt(resumed.session, intake, target,
                                           self._clock() + PREFILL_TTL_SECONDS, run_id)
        response = RedirectResponse(resumed.intake.assessment_path, status_code=303)
        response.set_cookie(_COOKIE, handle, max_age=PREFILL_TTL_SECONDS, path="/",
                            secure=True, httponly=True, samesite="strict")
        return response

    def _fresh(self, key, attempt):
        actor = attempt.session.actor_id
        if self._current(key) is not attempt or not self._store.session_is_active(key=key, actor_id=actor):
            return False
        # Rotation or expiry can happen while a provider read is outstanding.
        return (self._resolve(attempt.session, attempt.intake) == attempt.target
                and self._store.session_is_active(key=key, actor_id=actor)
                and self._current(key) is attempt)

    def restore(self, request, terms_revision):
        key = _key(request)
        attempt = self._current(key)
        if attempt is None:
            return None
        with attempt.lock:
            if not self._fresh(key, attempt):
                return None
            intake = attempt.intake.with_current_terms(terms_revision())
            payload = asdict(intake)
            if intake.permission_attested:
                payload["handoff_id"] = attempt.handoff_id
                if attempt.accepted:
                    payload["run_id"] = attempt.run_id
            return payload

    def submit(self, request, form, terms_revision):
        key = _key(request)
        attempt = self._current(key)
        if (attempt is None or attempt.run_id is None or not compare_digest(attempt.handoff_id, form.handoff_id)
                or attempt.intake.locale != form.locale
                or attempt.intake.terms_shown != form.terms_shown):
            raise PermissionError
        with attempt.lock:
            if (not self._fresh(key, attempt)
                    or not attempt.intake.with_current_terms(terms_revision()).permission_attested):
                raise PermissionError
            if not attempt.accepted:
                actual = self._accept(
                    request, run_id=attempt.run_id, authority=attempt.target.standing,
                    source_commit=attempt.target.commit,
                    intake=replace(attempt.intake, repository=attempt.target.repository),
                )
                if actual != attempt.run_id:
                    raise RuntimeError("ordinary_intake_receipt_mismatch")
                attempt.accepted = True
            return attempt.run_id
