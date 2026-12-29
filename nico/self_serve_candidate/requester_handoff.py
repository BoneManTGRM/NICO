"""Short-lived requester credential for accepting a single pinned ordinary intake."""
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from hashlib import sha256
import hmac
from secrets import compare_digest, token_bytes, token_urlsafe
from threading import Lock

from fastapi.responses import JSONResponse, RedirectResponse

from .download_binding import DownloadUnavailable, Principal
from .github_requester_standing import Standing
from .github_target import VerifiedTarget
from .intake_binding import verified_request_digest
from .issuer_policy import current_native_policy
from .oauth_state import TOKEN
from .pending_intake import PendingIntake, PendingRecovery
from .prefill_store import PREFILL_TTL_SECONDS, SqlRequesterPrefill
from .provider_download import VerifiedSession
from .run_identity import is_requester_run_id, new_requester_run_id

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


class FreshSignInRequired(PermissionError):
    """This worker cannot perform a provider read with an expired or absent token."""


@dataclass(repr=False)
class _Credential:
    session: VerifiedSession
    expires_at: float
    lock: Lock = field(default_factory=Lock)


class OrdinaryRequesterHandoff:
    """Store short-lived continuity in SQL and keep the GitHub bearer only in memory.

    A different worker can restore the form. A protected operation needing a
    new token completes during its own OAuth callback, even on another worker.
    The existing ordinary reservation owns the durable actor/target/run binding.
    """
    def __init__(self, *, resolve_target, accept, clock, key: bytes, store: SqlRequesterPrefill, reports=None,
                 pilot_scope=None, pinned_scope=None, recheck_target=None):
        if type(key) is not bytes or len(key) < 32:
            raise ValueError("invalid requester handoff key")
        self._key = hmac.digest(key, b"nico private requester pilot v1", "sha256") if pilot_scope else key
        self._store = store
        self._resolve = resolve_target
        self._recheck = recheck_target
        self._accept = accept
        self._clock = clock
        self.reports = reports
        self._pilot = pilot_scope is not None
        self._pinned_scope = pilot_scope or pinned_scope
        self._credentials = {}
        self._guard = Lock()

    def prune_expired(self):
        with self._guard:
            now = self._clock()
            for key in [k for k, value in self._credentials.items() if value.expires_at <= now]:
                del self._credentials[key]

    def _credential(self, key):
        with self._guard:
            item = self._credentials.get(key)
            return item if item and self._clock() < item.expires_at else None

    def _revoke(self, key):
        if key is not None:
            self._store.revoke_session(key)
            with self._guard:
                self._credentials.pop(key, None)

    def rotate(self, request):
        self._revoke(_key(request))

    def _issue(self, session, record, destination, *, perform=None, intent=None):
        self.prune_expired()
        if self._pilot:
            record = dict(record, pilot=True)
        handle = token_urlsafe(32)
        key = _session_key(handle)
        if intent is not None:
            from . import receiver_runtime
            if receiver_runtime.enabled():
                if self._pilot:
                    raise PermissionError
                record = dict(record, run_id=receiver_runtime.propose(key, record, intent))
        with self._guard:
            if len(self._credentials) >= _MAX_ACTIVE_SESSIONS or key in self._credentials:
                return JSONResponse({"reason": "handoff_unavailable"}, status_code=503)
            self._store.mark_session(key=key, actor_id=session.actor_id, record=record)
            self._credentials[key] = _Credential(session, self._clock() + PREFILL_TTL_SECONDS)
        # A callback may queue work during admission or a progress read. Bind
        # its replacement session first, and expose it only after success.
        try:
            response = perform(key) if perform is not None else None
        except Exception:
            self._revoke(key)
            raise
        if response is not None and response.status_code != 200:
            self._revoke(key)
            return response
        if response is None:
            response = RedirectResponse(destination, status_code=303)
        response.set_cookie(_COOKIE, handle, max_age=PREFILL_TTL_SECONDS, path="/",
                            secure=True, httponly=True, samesite="strict")
        return response

    def automatic_available(self, target=None):
        if self._pinned_scope is not None or self.reports is None or not self.reports.delivery_ready:
            return False
        policy = current_native_policy()
        return bool(policy and policy.from_installation and (
            target is None or policy.matches_scope(target.standing.actor_id, target.standing, target.commit)
        ))

    def _authorized_target(self, session, intake, record=None):
        if self._recheck is not None and record is not None and is_requester_run_id(record.get("run_id")):
            target = self._recheck(session, intake, record)
        else:
            target = self._resolve(session, intake)
        if intake.launch_id is not None and (target is None or not self.automatic_available(target)):
            return None
        if self._pinned_scope is not None and (
            target is None or target.standing.actor_id != session.actor_id
            or not self._pinned_scope.allows_pinned_request(session.actor_id, target.standing, target.commit)
        ):
            return None
        return target

    def issue(self, resumed):
        target = self._authorized_target(resumed.session, resumed.intake)
        if target is None or target.standing.actor_id != resumed.session.actor_id:
            return JSONResponse({"reason": "requester_authority_required"}, status_code=403)
        intake = resumed.intake
        run_id = intent = None
        if intake.permission_attested:
            intent = verified_request_digest(
                authority=target.standing, source_commit=target.commit,
                full_name=intake.full_name, permission_attested=True, terms_revision=intake.terms_shown,
                automatic=intake.launch_id is not None,
            )
            from . import receiver_runtime
            if not receiver_runtime.enabled():
                message = (intent + "/" + intake.locale).encode("ascii")
                run_id = new_requester_run_id(hmac.digest(self._key, message, "sha256"))
        draft = asdict(intake)
        if intake.launch_id is None:
            draft.pop("launch_id")
        record = {"intake": draft, "target": asdict(target), "locale": intake.locale,
                  "handoff_id": token_urlsafe(32), "run_id": run_id, "accepted": False}
        return self._issue(resumed.session, record, intake.assessment_path, intent=intent)

    def _fresh_target(self, key, actor, record, session):
        if session.actor_id != actor or not self._store.session_is_active(key=key, actor_id=actor):
            return False
        current = self._authorized_target(session, PendingIntake(**record["intake"]), record)
        return (isinstance(current, VerifiedTarget) and asdict(current) == record["target"]
                and self._store.session_is_active(key=key, actor_id=actor))

    def _read_session(self, key):
        shared = self._store.read_session(key)
        if shared is None:
            return None
        actor, record = shared
        if record.get("pilot", False) is not self._pilot:
            return None
        if self._pinned_scope is None:
            return shared
        if "intake" in record:
            target = record["target"]
            scope, commit = Standing(**target["standing"]), target["commit"]
            if scope.actor_id != actor:
                return None
        else:
            # A previously recovered receipt carries only a locator. The canonical
            # reservation determines its immutable scope, including after a restart.
            try:
                run = self.reports.store.bound_run(record["run_id"], Principal("https://github.com", str(actor)))
            except DownloadUnavailable:
                return None
            scope, commit = run.scope, run.commit
        return shared if self._pinned_scope.allows_pinned_request(actor, scope, commit) else None

    def restore(self, request, terms_revision):
        key = _key(request)
        shared = self._read_session(key)
        if shared is None:
            return None
        actor, record = shared
        if "intake" not in record:
            return {"run_id": record["run_id"], "locale": record["locale"], "recovered": True}
        credential = self._credential(key)
        if (not record["accepted"] and credential is not None
                and not self._fresh_target(key, actor, record, credential.session)):
            return None
        intake = PendingIntake(**record["intake"]).with_current_terms(terms_revision())
        payload = asdict(intake)
        if intake.launch_id is None:
            payload.pop("launch_id", None)
        elif not intake.permission_attested:
            # Preserve an unnamed draft without a launch capability. No
            # handoff or run locator is returned until fresh consent.
            payload.pop("launch_id")
            payload["automatic_draft"] = True
        if intake.permission_attested:
            payload["handoff_id"] = record["handoff_id"]
            payload["request_run_id"] = record["run_id"]
            if record["accepted"]:
                payload["run_id"] = record["run_id"]
        return payload

    def _pending(self, key, form):
        shared = self._read_session(key)
        if shared is None:
            raise PermissionError
        actor, record = shared
        if ("intake" not in record or not is_requester_run_id(record["run_id"])
                or not compare_digest(record["handoff_id"], form.handoff_id)
                or record["locale"] != form.locale or record["intake"]["terms_shown"] != form.terms_shown):
            raise PermissionError
        return actor, record

    def _submit_verified(self, request, key, actor, record, session, terms_revision, *, continuation_key=None):
        if not self._fresh_target(key, actor, record, session):
            raise PermissionError
        intake = PendingIntake(**record["intake"])
        if not intake.with_current_terms(terms_revision()).permission_attested:
            raise PermissionError
        if not record["accepted"]:
            target = record["target"]
            verify_continuation = None
            if self._pinned_scope is not None:
                if self.reports is None:
                    raise PermissionError
                # The worker may enter before record_accepted updates the form
                # receipt. The report store independently requires an accepted run.
                current_session = partial(self._run_session, continuation_key or key, require_accepted=False)
                verify_continuation = partial(self.reports.can_continue, current_session=current_session)
            from .receiver_runtime import submitting
            with submitting(key, record):
                actual = self._accept(request, run_id=record["run_id"], authority=Standing(**target["standing"]),
                                  source_commit=target["commit"], intake=replace(intake, repository=target["repository"]),
                                  verify_continuation=verify_continuation)
            if actual != record["run_id"]:
                raise RuntimeError("ordinary_intake_receipt_mismatch")
            self._store.record_accepted(key, actor, record)
        return record["run_id"]

    def submit(self, request, form, terms_revision):
        key = _key(request)
        self._pending(key, form)
        local = self._credential(key)
        if local is None:
            raise FreshSignInRequired
        with local.lock:
            actor, record = self._pending(key, form)
            return self._submit_verified(request, key, actor, record, local.session, terms_revision)

    def recovery_action(self, request, form):
        if form.action == "accept":
            key = _key(request)
            actor, record = self._pending(key, form)
            if record["run_id"] != form.run_id:
                raise PermissionError
            replacement = token_bytes(32)
            self._store.transfer_to_oauth(key, replacement, actor)
            with self._guard:
                self._credentials.pop(key, None)
            return PendingRecovery(form.action, form.run_id, form.locale, replacement.hex(), form.handoff_id, form.terms_shown)
        if self.reports is None:
            raise RuntimeError("requester_report_storage_unavailable")
        action = PendingRecovery(form.action, form.run_id, form.locale,
                                 handoff_id=form.handoff_id, terms_shown=form.terms_shown)
        self.rotate(request)
        return action

    def finish_recovery(self, request, resumed, terms_revision):
        action, session = resumed.intake, resumed.session
        if action.action == "accept":
            original = bytes.fromhex(action.session_key)
            actor, record = self._pending(original, action)
            if actor != session.actor_id or record["run_id"] != action.run_id:
                raise PermissionError
            def accept(key):
                self._submit_verified(request, original, actor, record, session, terms_revision, continuation_key=key)
                self._revoke(original)

            return self._issue(session, dict(record, accepted=True), action.assessment_path, perform=accept)
        if self.reports is None:
            raise RuntimeError("requester_report_storage_unavailable")
        record = {"run_id": action.run_id, "locale": action.locale, "accepted": True}
        if action.action == "resume":
            self.reports.authorized_resume(request, action.run_id, session)
            return self._issue(session, record, action.assessment_path)
        if action.action == "download":
            return self.reports.read(request, run_id=action.run_id, locale=action.locale,
                                     action="download", session=session)

        def progress(key):
            response = self.reports.read(request, run_id=action.run_id, locale=action.locale,
                                         action="progress", session=session, current_session=partial(self._run_session, key))
            response.headers["Content-Language"] = action.locale
            return response

        return self._issue(session, record, action.assessment_path, perform=progress)

    def session_reader(self, request):
        return partial(self._run_session, _key(request))

    def _run_session(self, key, run_id, *, require_accepted=True):
        credential = self._credential(key)
        if credential is None:
            raise FreshSignInRequired
        shared = self._read_session(key)
        if shared is None:
            raise FreshSignInRequired
        actor, record = shared
        if ((require_accepted and record.get("accepted") is not True) or record.get("run_id") != run_id
                or credential.session.actor_id != actor):
            raise PermissionError
        return credential.session
