"""One private, initialized NICO custodian. No HTTP routes or automatic setup.

A release binds two independently confirmed people to existing GitHub accounts,
operator permissions and detached verification keys. A GitHub login selects an
identity only. Database membership, both private sessions and a separately
signed exact grant are all required, including at the final transaction.
"""
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from hashlib import sha256
from hmac import compare_digest
import os
import secrets
from threading import Lock, local
from time import monotonic, time

from nico import admin_security as admin
from nico import ordinary_architecture_review_export as origin
from nico.ordinary_direct_policy_v1 import SignedPolicy
from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from nico.self_serve_candidate.oauth_state_store import SqlOAuthStateStore
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.runtime_mount import _QUERY_STATE
from scripts import ordinary_reviewer_enrollment_v1 as enrollment
from scripts import ordinary_reviewer_publisher_v1 as publisher
from scripts.ordinary_architecture_review import _encode
from scripts.ordinary_reviewer_identity_v1 import PrivateIdentity
from scripts.ordinary_reviewer_ingress_v1 import require_ingress
from scripts.ordinary_reviewer_standing_reader_v1 import PrivateReviewerStanding


@dataclass(frozen=True, slots=True, repr=False)
class Member:
    principal: str
    github_id: int
    authority: str
    verification_key: bytes


# Historical, deliberately insufficient default. The reviewed set includes
# this file. Supply approvals via a detached Release, never by editing these
# bytes or deriving trust from the checkout.
_SOURCE_PINS = (
    ("scripts/ordinary_architecture_conformance_v1.py",
     "c988773d8641d1398f93550e3f5c24e8ea3707337f139a46d61a563e45fc7cbb"),
    ("scripts/ordinary_continuity_source_v1.py",
     "8777bfb08187a01f847b83fedca9176f3cd931296c6502561d913bda7236d59a"),
)


@dataclass(frozen=True, slots=True, repr=False)
class OwnerStatusReader:
    """Detached approval of one private, verdict-only installation."""
    service: str
    database: str
    role: str
    view_sha256: str
    reader_oid: int
    owner_oid: int
    schema_owner_oid: int
    pin_table_oid: int
    function_sha256: str
    pin_guard_sha256: str
    pin_sha256: str


@dataclass(frozen=True, slots=True, repr=False)
class Release:
    owner: Member
    reviewer: Member
    issuer: str
    issuer_key: bytes
    sign: Callable[[bytes], bytes]
    redirect: str
    # Detached approval on the exact release. Existing installations have
    # no permission to display the new evidence until separately reviewed.
    conformance_sources: tuple[tuple[str, str], ...] = _SOURCE_PINS
    # One separately reviewed declaration for this exact release. Never
    # obtain a policy, its digest or a verification key from the case.
    direct_policy: SignedPolicy | None = None
    # Exact private release only. No effect on study grants or signing keys.
    controlled_release_root: str | None = None
    owner_status_reader: OwnerStatusReader | None = None


# Release-owned only. Configuration, credential input, a requester, a grant or
# a stored row can never nominate a key, a principal or a signing function.
_RELEASE: Release | None = None
_INSTANCE = None
_LOCK = Lock()
_SLOTS = ("owner", "reviewer")
# Share the same column checks between the private preflight and host creation.
_TABLES = {
    "roles": "slot,binding,withdrawn",
    "sessions": "session_id,slot,binding,operator_hash,expires_at,operator_until,revoked",
    "grants": "grant_id,owner_id,reviewer_id,purpose,scope_sha256,expires_at,revoked",
    "worksheets": "grant_id,decision_sha256,recorded_at",
    "heads": "root,head,position_index",
    "decisions": "receipt,root,previous,phase,claim,recorded_at,grant_id,expires_at",
    "outputs": "receipt,audience_sha256,payload_sha256,payload,consumed_at",
}
_SCHEMA_PROBES = {"oauth": _QUERY_STATE, **{
    table: f"SELECT {fields} FROM nico_review_{table} LIMIT 0" for table, fields in _TABLES.items()
}}
_PURPOSES = (enrollment._FREEZE, enrollment._ORIGIN, enrollment.binding.PURPOSE, origin._PURPOSE,
             "nico.architecture-run-authorization.v1", "nico.architecture-participants.v1")


def _private(reason):
    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception:
                raise PermissionError(reason) from None
        return call
    return decorate


def _binding(release, slot):
    member = getattr(release, slot)
    return sha256(_encode([release.issuer, release.issuer_key.hex(), release.redirect, slot,
                           member.principal, member.github_id, member.authority,
                           member.verification_key.hex()])).hexdigest()


class _Handle:
    """An in-process reference, never a cookie, parameter or serialized token."""

    __slots__ = ()

    def __reduce_ex__(self, protocol):
        raise TypeError("private_login_not_serializable")


@dataclass(frozen=True, slots=True, repr=False)
class _Login(_Handle):
    handle: _Handle
    slot: str
    binding: str
    session_id: str
    actor: object
    operator: str
    digest: bytes
    proof: bytes
    expiry: datetime
    operator_until: datetime
    deadline: float


@dataclass(frozen=True, slots=True, repr=False)
class _Grant:
    grant_id: str
    purpose: str
    scope: str
    expiry: datetime

    def message(self, slot):
        return b"nico.ordinary-review.exact-grant.v1\0" + _encode(
            [slot, self.grant_id, self.purpose, self.scope, self.expiry.isoformat()])


def _grant(pair, purpose, scope, expiry):
    require(enrollment.valid_digest(scope) and enrollment.binding._identifier(purpose))
    if purpose.startswith("nico.declared-python.v2."):
        from nico import declared_python_release_v2 as controlled

        require(type(_RELEASE) is Release and _RELEASE.controlled_release_root == controlled.ROOT
                and purpose in controlled.PURPOSES, "private_v2_grant_unavailable")
    elif purpose not in _PURPOSES:
        from scripts import ordinary_architecture_study as study
        require(purpose in {study._VERSION + "." + step for step in study._STEPS})
    require(enrollment.binding._utc(expiry)
            and datetime.now(UTC) < expiry <= min(s.expiry for s in pair))
    # The clear signing message contains no session handles, operator digests
    # or credentials. Replacement changes the commitment even for the same user.
    grant_id = sha256(_encode([[[s.session_id, s.binding] for s in pair],
                               purpose, scope, expiry.isoformat()])).hexdigest()
    return _Grant(grant_id, purpose, scope, expiry)


def _configured_credential(authority):
    if authority == "nico_admin":
        return os.getenv(admin.ADMIN_TOKEN_ENV, "")
    return next((secret for secret, role, _ in admin._configured_operator_passwords()
                 if authority == role), None)


def _session_signing_ready():
    # Same dedicated signing key and credential separation as specialist
    # readiness. Do not issue a token to diagnose a disabled deployment.
    from nico.specialist_access_v1 import _session_secret

    secret = _session_secret()
    if not secret:
        return False
    values = [secret]
    for key in (admin.ADMIN_TOKEN_ENV, admin.COMPREHENSIVE_OPERATOR_PASSWORD_ENV,
                admin.SARA_OPERATOR_PASSWORD_ENV, "NICO_REQUESTER_GITHUB_CLIENT_SECRET"):
        value = os.getenv(key, "").strip().encode("utf-8")
        if value:
            if any(compare_digest(value, other) for other in values):
                return False
            values.append(value)
    return True


class _Transaction:
    """Active only on this synchronous stack and under the database lock."""

    def __init__(self, host, cursor, pair):
        self.host = host
        self.cursor = cursor
        self.pair = pair
        self.grants = {}
        self.deadline = min(login.expiry for login in pair)
        self.fresh_until = None
        self.standing = None
        self.operation_until = None

    def limit(self, deadline):
        self.deadline = min(self.deadline, deadline)

    def check(self, purpose, scope):
        self.host._check()
        require(self.host._local.transaction is self and self.host._pair() == self.pair)
        for login in self.pair:
            self.host._permission(login)
        grant_id, expiry = db.exact(self.cursor, self.pair, purpose, scope)
        if (purpose, scope) not in self.grants:
            self.host._scope(self.cursor, purpose, scope, expiry)
        grant = _grant(self.pair, purpose, scope, expiry)
        require(grant.grant_id == grant_id and self.grants.setdefault((purpose, scope), grant) == grant)
        self.limit(expiry)
        return grant

    def authorized(self, purpose, scope):
        require((purpose, scope) in self.grants)
        return self.check(purpose, scope)

    def finish(self, *, report=None):
        require(self.grants and self.standing is not None)
        for purpose, scope in self.grants:
            self.check(purpose, scope)
        pins = self.host.pins
        reader = enrollment.host_standing_reader(issuer=pins.session_issuer, verification_key=pins.issuer_key)
        require(reader(self.pair[1].digest) == self.standing, "private_review_assertion_changed")
        if report is not None:
            self.limit(report.valid_until)
        self.cursor.execute("SELECT clock_timestamp() < %s", (self.deadline,))
        require(self.cursor.fetchone()[0] is True, "private_review_decision_expired")
        if report is not None:
            # Re-read the native halt flag and policy after all blocking
            # review queries. Account for the policy read in both clocks.
            require(self.host._report_cursor(report) is self.cursor and report.authorize(self.cursor) is True)
        require(datetime.now(UTC) < self.deadline
                and (self.operation_until is None or monotonic() < self.operation_until)
                and self.fresh_until is not None and monotonic() < self.fresh_until,
                "private_review_decision_expired")


class _Host:
    def __init__(self, app, release, *, natural_profile=None):
        self.app = app
        self.natural_profile = natural_profile
        self.private_retention = None
        self.store = enrollment._store(app)
        self.release = release
        self.identity = PrivateIdentity(self.store, release.redirect)
        self._local = local()
        self._changes = Lock()
        self.pending = SqlOAuthStateStore(self.store._connection_factory, dialect="postgres")
        self._logins = {}
        owner, reviewer = release.owner, release.reviewer
        require(type(owner) is Member and type(reviewer) is Member
                and all(type(p.github_id) is int and p.github_id > 0 for p in (owner, reviewer))
                and owner.github_id != reviewer.github_id and callable(release.sign)
                and all(p.principal == f"github:{p.github_id}" for p in (owner, reviewer)))
        self.bindings = {s: _binding(release, s) for s in _SLOTS}
        self.pins = enrollment._Custodians(
            owner=owner.principal, owner_key=owner.verification_key, owner_authority=owner.authority,
            reviewer=reviewer.principal, reviewer_key=reviewer.verification_key, authority=reviewer.authority,
            session_issuer=release.issuer, issuer_key=release.issuer_key,
            read_current=self.read_current, transaction=self.transaction, direct_policy=release.direct_policy,
        )

    def _check(self):
        require(self is _INSTANCE and self.release is _RELEASE and _session_signing_ready()
                and enrollment._trust() is self.pins and enrollment._store(self.app) is self.store)
        require_ingress(self.release.redirect)
        if self.natural_profile is not None:
            from scripts.ordinary_natural_passkey_v2 import standalone_profile

            require(standalone_profile(self.app) is self.natural_profile
                    and self.natural_profile.valid_from <= datetime.now(UTC) < self.natural_profile.expires_at
                    and (self.private_retention is None or self.private_retention.ready()))

    def _scope(self, cur, purpose, scope, expiry):
        if self.natural_profile is not None:
            from scripts.ordinary_natural_passkey_v2 import private_scope

            require(expiry <= self.natural_profile.expires_at)
            private_scope(cur, self, purpose, scope)

    @_private("private_review_enrollment_denied")
    def enroll(self):
        """Deliberate private release step. No identities or rights from arguments."""
        require(self.natural_profile is None)
        self._check()
        with db.locked(self.store) as cur:
            db.enroll_roles(cur, self.bindings)
            self._check()

    def _origin(self):
        access, _ = self._local.origin
        self._check()
        self._pair()
        require(self.app.state.ordinary_origin_handoff is self.handoff
                and self.handoff.reports is origin._HOST.reports)
        return access

    def _requester(self, run_id):
        require(self._origin().run.run_id == run_id)
        return self._local.origin[1](run_id)

    @contextmanager
    def requester_origin(self, request, *, run_id, tree, receipt_sha256, expires_at, retain_until):
        """Bind the existing accepted requester separately from both review logins.

        Use only inside the private host. This prepares a scope for signatures,
        never an authorization from the browser or draft.
        """
        self._check()
        require(self.handoff is not None and getattr(self._local, "origin", None) is None)
        try:
            with db.locked(self.store) as cur:
                pair = self._pair()
                self._live(cur, pair)
                read = self.handoff.session_reader(request)
                run = self.handoff.reports._authorized(run_id, read(run_id))
                self._live(cur, pair)
        except Exception:
            raise PermissionError("private_review_requester_session_unavailable") from None
        access = origin.OriginReviewAccess(
            run, self.pins.reviewer, expires_at, retain_until, tree, receipt_sha256,
            origin.repository_snapshot_id(run_id, run.repository),
            "ledger_comprehensive_" + run_id.removeprefix("comprun_"))
        self._local.origin = access, read
        try:
            normalized = origin._live_access(self.pins.reviewer, self._origin)
            yield origin._PURPOSE, origin._origin_scope(normalized)
        finally:
            del self._local.origin

    @_private("private_review_delivery_denied")
    def receive(self, *, operation, codes, states, binding_cookies):
        """Private recipient callback only. Return one audience's bytes after commit."""
        from nico import ordinary_architecture_decision as custody
        from nico import ordinary_review_outbox_v1 as outbox
        from scripts import ordinary_architecture_study as study

        self._check()
        receipt = operation.receipt
        require(enrollment.valid_digest(receipt))
        recipient = self.identity.finish(codes=codes, states=states, binding_cookies=binding_cookies,
                                         receipt=receipt)
        principal = f"github:{recipient.actor_id}"
        source = custody._AUTHORITY
        plan = study._PLAN
        require(source is not None and plan is not None)
        root = study._revision(plan)
        expected = study._participants(plan, self.pins)
        role, = [name for name, person in expected.items() if person == principal]
        browser = self.app.state.ordinary_review_browser
        with browser.finalizing(operation), enrollment._decision_boundary(self.pins) as tx:
            tx.operation_until = operation.deadline
            tx.cursor.execute("""SELECT previous,phase,grant_id,expires_at FROM nico_review_decisions
                                 WHERE root=%s AND receipt=%s""", (root, receipt))
            previous, phase, grant_id, deadline = tx.cursor.fetchone()
            tx.limit(deadline)
            purpose, scope = study._scope(root, previous, phase)

            def check():
                require(custody._AUTHORITY is source and study._PLAN is plan
                        and self.identity.current(recipient))
                roster = source.current_participants(tx.cursor, root=root, scope_sha256=scope)
                require(type(roster) is dict and roster == expected)
                enrollment._standing(self.pins, tx.pair[1].digest, scope_sha256=scope, purpose=purpose)
                require(tx.authorized(purpose, scope).grant_id == grant_id)

            check()
            payload = outbox.take(tx.cursor, root=root, receipt=receipt, role=role,
                                  principal=principal, grant_id=grant_id)
            check()
        return payload

    def begin_sign_in(self, slot):
        self._check()
        if self.natural_profile is not None:
            from scripts.ordinary_natural_passkey_v2 import _available

            with db.locked(self.store) as cur:
                _available(cur, self, self.natural_profile)
        return self.identity.begin(slot=slot)

    def begin_delivery(self, receipt):
        self._check()
        require(self.natural_profile is None and enrollment.valid_digest(receipt))
        return self.identity.begin(receipt=receipt)

    def predecessor(self, cur, slot):
        db.role(cur, slot, self.bindings[slot])
        cur.execute("""SELECT session_id FROM nico_review_sessions
                       WHERE slot=%s AND NOT revoked FOR UPDATE""", (slot,))
        return cur.fetchone()

    @_private("private_review_login_denied")
    def sign_in(self, *, codes, states, binding_cookies, token, credential, operation):
        self._check()
        expected_slot = operation.slot
        # exchange_github_actor requires exactly 28,800 seconds. Bound from
        # before the exchange and never extend a shorter specialist session.
        provider_until = datetime.fromtimestamp(int(time()) + 28_800, UTC)
        actor = self.identity.finish(codes=codes, states=states, binding_cookies=binding_cookies,
                                     slot=expected_slot)
        slot, = [s for s in _SLOTS if getattr(self.release, s).github_id == actor.actor_id]
        require(slot == expected_slot)
        digest, proof, operator_until = enrollment._permission(token, credential, owner=slot == "owner")
        expiry = min(provider_until, operator_until)
        # The standing file contains only non-bearer commitments. Never store
        # the OAuth bearer, the specialist token or the password in PostgreSQL.
        login = _Login(_Handle(), slot, self.bindings[slot], sha256(secrets.token_bytes(32)).hexdigest(),
                       actor, token, digest, proof, expiry, operator_until,
                       monotonic() + (expiry - datetime.now(UTC)).total_seconds())
        browser = self.app.state.ordinary_review_browser
        with browser.finalizing(operation), self._changes:
            natural = getattr(operation, "natural", False)
            if self.natural_profile is not None:
                require(natural is (slot == "owner"))
            if natural:
                require(slot == "owner" and browser.natural is not None)
            with db.locked(self.store) as cur:
                self._check()
                require(self.predecessor(cur, slot) == operation.predecessor)
                self._permission(login)
                db.replace(cur, login)
                if natural:
                    binding, cookie = browser.natural.prepare_cookie(cur, login)
                elif self.natural_profile is not None:
                    from scripts.ordinary_natural_passkey_v2 import _available

                    _available(cur, self, self.natural_profile)
                publisher._withdraw()
                self._check()
                self._permission(login)
                require(monotonic() < operation.deadline)
            self._logins[slot] = login
            if natural:
                # Publish both browser and operator bindings only after commit.
                browser.natural.commit_cookie(binding)
                operation.natural_cookie = cookie
        return login.handle

    def _permission(self, login):
        member = getattr(self.release, login.slot)
        require(login.binding == _binding(self.release, login.slot)
                and member.github_id == login.actor.actor_id and monotonic() < login.deadline)
        digest, proof, expiry = enrollment._permission(
            login.operator, _configured_credential(member.authority), owner=login.slot == "owner")
        require(compare_digest(digest, login.digest) and compare_digest(proof, login.proof)
                and expiry == login.operator_until, "private_review_permission_changed")

    def _pair(self):
        pair = tuple(self._logins.get(s) for s in _SLOTS)
        require(all(type(login) is _Login for login in pair), "private_review_both_sessions_required")
        require(getattr(self._local, "reviewer", None) is pair[1].handle
                and pair[0].digest != pair[1].digest and pair[0].session_id != pair[1].session_id)
        return pair

    def _live(self, cur, pair):
        for login in pair:
            db.session(cur, login)
            self._permission(login)
            require(self.identity.current(login.actor), "private_review_identity_unavailable")
        self._check()
        require(self._pair() == pair)
        for login in pair:
            self._permission(login)
            db.session(cur, login)

    @contextmanager
    def reviewing(self, handle):
        """Only the private operator host can retain and present the sign-in handle."""
        self._check()
        require(getattr(self._local, "reviewer", None) is None and type(handle) is _Handle)
        self._local.reviewer = handle
        try:
            self._pair()
            yield
        finally:
            del self._local.reviewer

    @_private("private_review_scope_unavailable")
    def grant_messages(self, *, purpose, scope, expires_at):
        with db.locked(self.store) as cur:
            pair = self._pair()
            self._live(cur, pair)
            self._scope(cur, purpose, scope, expires_at)
            grant = _grant(pair, purpose, scope, expires_at)
            return {slot: grant.message(slot) for slot in _SLOTS}

    @_private("private_review_grant_denied")
    def authorize(self, *, purpose, scope, expires_at, owner_signature, reviewer_signature):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        with db.locked(self.store) as cur:
            pair = self._pair()
            grant = _grant(pair, purpose, scope, expires_at)
            for slot, signature in zip(_SLOTS, (owner_signature, reviewer_signature), strict=True):
                key = getattr(self.release, slot).verification_key
                Ed25519PublicKey.from_public_bytes(key).verify(signature, grant.message(slot))
            self._live(cur, pair)
            self._scope(cur, purpose, scope, expires_at)
            db.authorize(cur, pair, grant)
        if self.natural_profile is not None:
            from scripts import ordinary_natural_passkey_v2 as keys

            if keys._private_signing(self.natural_profile):
                # Only after the two signatures and exact archived scope committed.
                # A crash here is recovered with advance(), never by reissuing a grant.
                from scripts.ordinary_natural_workflow_v2 import advance

                advance(self.app)
        return grant.grant_id

    def _report_cursor(self, report):
        from nico.self_serve_candidate.report_store import RequesterReportStore, _ReportWrite

        # A recovered controller can have a different store from an older
        # mounted router. Never authorize a write across those generations.
        require(type(report) is _ReportWrite and report.cursor is not None
                and type(self.handoff) is OrdinaryRequesterHandoff and not self.handoff._pilot
                and self.app.state.ordinary_origin_handoff is self.handoff
                and self.handoff.reports.store is report.store
                and type(report.store) is RequesterReportStore and report.store.pilot is False
                and report.store.dialect == "postgres"
                and report.store._connect is self.store._connection_factory,
                "private_review_report_store_mismatch")
        return report.cursor

    @contextmanager
    def transaction(self, *, nonblocking=False, report=None, _start_cursor=None):
        """Enrollment and the study writer share this cursor with every live recheck."""
        self._check()
        require(self.natural_profile is None or (report is None and _start_cursor is None))
        require(getattr(self._local, "transaction", None) is None)
        tx = None
        try:
            borrowed = None if report is None else self._report_cursor(report)
            if _start_cursor is not None:
                from nico import declared_python_release_v2 as controlled

                require(report is None and nonblocking and self.release.controlled_release_root == controlled.ROOT)
                borrowed = _start_cursor
            with db.locked(self.store, maintenance=nonblocking, report_cursor=borrowed) as cur:
                if nonblocking:
                    # A scoring thread may already own a canonical run lock.
                    cur.execute("SET LOCAL lock_timeout = '500ms'")
                tx = _Transaction(self, cur, self._pair())
                self._local.transaction = tx
                try:
                    yield tx
                    if _start_cursor is not None:
                        require(len(tx.grants) == 1 and next(iter(tx.grants))[0] == controlled.START)
                    tx.finish(report=report)
                finally:
                    del self._local.transaction
        except Exception:
            # A busy scorer cannot withdraw another transaction's assertion.
            # A signed file is never sufficient, including after a failed commit.
            if tx is not None:
                _invalidate_mount()
            raise PermissionError("private_review_transaction_denied") from None

    def _read(self, tx, digest, purpose, scope, nonce):
        require(type(nonce) is bytes and len(nonce) == 32
                and type(digest) is bytes and compare_digest(tx.pair[1].digest, digest))
        started = monotonic()
        tx.check(purpose, scope)
        self._live(tx.cursor, tx.pair)
        tx.check(purpose, scope)
        checked = datetime.now(UTC)
        owner, reviewer = tx.pair
        pair = PrivateReviewerStanding(self.pins.session_issuer, self.pins.owner, owner.session_id,
                                       self.pins.reviewer, reviewer.session_id, digest,
                                       min(owner.expiry, reviewer.expiry))
        publisher._publish(pair, verification_key=self.pins.issuer_key, sign=self.release.sign)
        tx.standing = pair
        tx.fresh_until = started + 15
        tx.check(purpose, scope)
        return enrollment.CurrentAuthorization(pair, self.pins.owner_authority, self.pins.authority,
                                               True, True, purpose, scope, nonce, checked)

    def read_current(self, digest, purpose, scope, nonce):
        tx = getattr(self._local, "transaction", None)
        if tx is not None:
            return self._read(tx, digest, purpose, scope, nonce)
        with self.transaction() as tx:
            return self._read(tx, digest, purpose, scope, nonce)

    @_private("private_review_logout_unconfirmed")
    def logout(self, handle):
        # A stale handle must not cancel a replacement login.
        with self._changes:
            login, = [s for s in self._logins.values() if s.handle is handle]
            with db.locked(self.store) as cur:
                if db.end(cur, login.slot, login.session_id):
                    _invalidate_mount()
            self._logins.pop(login.slot)

    @_private("private_review_revocation_unconfirmed")
    def revoke(self, *, grant_id):
        with db.locked(self.store) as cur:
            db.revoke(cur, grant_id)
            _invalidate_mount()

    @_private("private_review_withdrawal_unconfirmed")
    def revoke_session(self, slot, *, withdraw_role=False):
        """Private deny-only operator action. Also works after feature shutdown."""
        require(slot in _SLOTS and type(withdraw_role) is bool)
        with self._changes:
            with db.locked(self.store) as cur:
                db.end(cur, slot, withdraw=withdraw_role)
                _invalidate_mount()
            self._logins.pop(slot, None)

    @_private("private_review_retention_unavailable")
    def prune(self):
        with self._changes:
            stale = []
            with db.locked(self.store, maintenance=True) as cur:
                db.prune(cur)
                for slot, login in self._logins.items():
                    if (login.expiry <= datetime.now(UTC) or monotonic() >= login.deadline
                            or not db.active(cur, login)):
                        db.end(cur, slot, login.session_id)
                        stale.append(slot)
                if stale:
                    _invalidate_mount()
            for slot in stale:
                self._logins.pop(slot)
        browser = getattr(self.app.state, "ordinary_review_browser", None)
        if browser is not None:
            browser.prune()
        if self.natural_profile is None:
            self.pending.prune_expired(time())
        else:
            with self.pending._transaction() as cur:
                cur.execute("""DELETE FROM nico_self_serve_oauth_pending
                               WHERE redirect_uri=%s AND expires_at<=%s""", (self.release.redirect, time()))


def _invalidate_mount():
    try:
        publisher._withdraw()
    except PermissionError:
        # Filesystem failure must never roll back database revocation.
        pass


@_private("private_review_storage_unavailable")
def prepare_storage(app):
    """Separately authorized migration only. Never called by open_private_review."""
    require(_RELEASE is not None and os.getenv(enrollment._ENABLED) == "1")
    db.prepare_schema(enrollment._store(app))


@_private("private_review_host_unavailable")
def open_private_review(app, *, natural_profile=None):
    """Compose private hooks. Only a bound standalone profile mounts its own boundary here."""
    global _INSTANCE
    with _LOCK:
        if _INSTANCE is not None:
            require(_INSTANCE.app is app and _INSTANCE.natural_profile is natural_profile)
            _INSTANCE._check()
            return _INSTANCE
        require(os.getenv(enrollment._ENABLED) == "1" and type(_RELEASE) is Release
                and enrollment._CUSTODIANS is None and origin._HOST is None)
        require_ingress(_RELEASE.redirect)
        require(_session_signing_ready())
        host = _Host(app, _RELEASE, natural_profile=natural_profile)
        with db.locked(host.store) as cur:
            for statement in _SCHEMA_PROBES.values():
                cur.execute(statement)
        host.handoff = getattr(app.state, "ordinary_origin_handoff", None)
        require(natural_profile is None or host.handoff is None)
        if host.handoff is not None:
            require(type(host.handoff) is OrdinaryRequesterHandoff and not host.handoff._pilot
                    and host.handoff.reports.delivery_ready is True)
        enrollment._CUSTODIANS = host.pins
        try:
            enrollment._trust()
            if host.handoff is not None:
                origin._HOST = origin.OriginHost(host.handoff.reports, host._requester, host._origin)
            _INSTANCE = host
            if natural_profile is None:
                app.state.ordinary_review_prune = host.prune
            else:
                from scripts.ordinary_reviewer_operator_v1 import _install_natural_only

                _install_natural_only(host)
            return host
        except Exception:
            _INSTANCE = None
            enrollment._CUSTODIANS = None
            origin._HOST = None
            raise
