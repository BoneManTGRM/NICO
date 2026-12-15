"""Private Architecture custody on the existing named-review PostgreSQL host.

Only the release may pin principals, verification keys, producers and receipts.
No login, route, signer, role enrollment or database migration at import time.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import os
import re
from threading import Lock, local
from typing import TYPE_CHECKING

from nico import ordinary_architecture_approval as policy
from nico import ordinary_architecture_decision as decision
from nico import ordinary_review_outbox_v1 as outbox
from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require

if TYPE_CHECKING:
    from scripts.ordinary_architecture_study import StudyPlan

_PARTICIPANTS = "nico.architecture-participants.v1"
_LABELERS = outbox._LABELERS
_ROLES = ("author", "adjudicator", "approver", *_LABELERS)
_LOCK = Lock()


class _InvalidInput(Exception):
    pass


@dataclass(frozen=True, slots=True, repr=False)
class Roster:
    # Each row is (role, immutable GitHub principal, Ed25519 verification key).
    members: tuple[tuple[str, str, bytes], ...]
    producer_ids: tuple[str, ...]
    expires_at: datetime


@dataclass(frozen=True, slots=True, repr=False)
class SignedPlan:
    plan: StudyPlan
    owner_signature: bytes
    reviewer_signature: bytes


@dataclass(frozen=True, slots=True, repr=False)
class SignedInput:
    role: str
    name: str
    digest: str
    recorded_at: datetime
    signature: bytes
    body: bytes


@dataclass(frozen=True, slots=True, repr=False)
class AcceptanceProof:
    """Release-pinned final event and original independent approver signature."""
    root: str
    roster_sha256: str
    receipt: str
    grant_id: str
    approver_key: bytes
    approval_at: datetime
    signature: bytes
    committed_at: datetime
    custodian: str


# Supplied only by an independently reviewed release. No dynamic imports,
# process environment lookup, requester-selected files or database trust keys.
_ROSTER: Roster | None = None
_STUDY: SignedPlan | None = None
_SCORING: AcceptanceProof | None = None
_ARCHIVED: tuple[AcceptanceProof, ...] = ()


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _utc(value):
    return type(value) is datetime and value.tzinfo is UTC


def _principal(value):
    return type(value) is str and re.fullmatch(r"github:[1-9][0-9]*", value)


def _key(value):
    return type(value) is bytes and len(value) == 32 and any(value)


def document_message(*, root, roster_sha256, head, purpose, scope, grant_id, role, principal,
                     name, digest, recorded_at):
    """Canonical bytes for an independent role signer. No document or credentials."""
    require(all(policy._digest(v) for v in (root, roster_sha256, head, scope, grant_id, digest))
            and _utc(recorded_at) and _principal(principal) and role in (*_ROLES, "custodian")
            and type(name) is str and re.fullmatch("[a-z0-9_]{1,96}", name))
    return b"nico.architecture-study-input.v1\0" + _encode(
        [root, roster_sha256, head, purpose, scope, grant_id, role, principal, name, digest,
         recorded_at.isoformat()])


def _verify(key, signature, **fields):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    require(_key(key) and type(signature) is bytes and len(signature) == 64)
    Ed25519PublicKey.from_public_bytes(key).verify(signature, document_message(**fields))


def _final_output(release):
    return _encode({"acceptance": decision.acceptance(release), "study_sha256": release.authentication.study_sha256})


def _verify_acceptance(release, pin):
    """Reproduce the final event offline. Its pinned head commits to all prior phases."""
    auth = release.authentication
    require(type(pin) is AcceptanceProof and type(auth) is policy.IntakeAuthentication
            and _utc(pin.committed_at) and _utc(pin.approval_at) and pin.approval_at <= pin.committed_at
            and policy._digest(pin.receipt) and _principal(pin.custodian)
            and len(auth.reviewers) == len(_LABELERS)
            and all(_principal(p) for p in (auth.author, auth.adjudicator, auth.approved_by, *auth.reviewers))
            and pin.custodian not in (auth.author, auth.adjudicator, auth.approved_by, *auth.reviewers))
    head = auth.study_sha256
    purpose, scope = decision.study_scope(pin.root, head, "approval")
    _verify(pin.approver_key, pin.signature, root=pin.root, roster_sha256=pin.roster_sha256,
            head=head, purpose=purpose, scope=scope, grant_id=pin.grant_id,
            role="approver", principal=auth.approved_by, name="approval", digest=release.approval_sha256,
            recorded_at=pin.approval_at)
    output = policy._sha(_final_output(release))
    event = {"version": decision.STUDY, "previous": head, "phase": "approval", "claim": False,
             "inputs": {"approval": ["approver", auth.approved_by, release.approval_sha256,
                                      pin.approval_at.isoformat(), True]},
             "outputs": [["custodian", pin.custodian, output]], "recorded_at": pin.committed_at.isoformat()}
    require(decision._commitment(event) == pin.receipt)
    return output


def acceptance_time(release, policy_record):
    """Archived projections never consult today's sessions, authority or grant."""
    for pin in ((_SCORING,) if release is policy._RELEASE else _ARCHIVED):
        try:
            _verify_acceptance(release, pin)
            if policy_record.active(pin.committed_at):
                return pin.committed_at
        except Exception:
            continue
    return None


def reviewed_packet(directory, *, evaluate, approval_sha256, authentication):
    """Release preparation only. Verify four canonical files against the
    independently pinned final event and support record. Never install them.
    """
    require(type(_SCORING) is AcceptanceProof and type(authentication) is policy.IntakeAuthentication)
    candidate = policy.read_candidate(directory, evaluate=evaluate, approval_sha256=approval_sha256,
                                      authentication=authentication)
    _verify_acceptance(candidate, _SCORING)
    record = policy._validate_package(candidate, current_inputs=True)
    require(record and record.active(_SCORING.committed_at) and _SCORING.committed_at <= datetime.now(UTC))
    return candidate


def prepare_storage(app):
    """Explicit migration only, after private named-review storage is authorized."""
    from scripts import ordinary_reviewer_enrollment_v1 as enrollment
    from scripts import ordinary_reviewer_sessions_v1 as sessions

    require(sessions._RELEASE is not None and os.getenv(enrollment._ENABLED) == "1")
    with db.locked(enrollment._store(app)) as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS nico_architecture_rosters (
            root TEXT PRIMARY KEY, roster_sha256 TEXT NOT NULL,
            owner_binding TEXT NOT NULL, reviewer_binding TEXT NOT NULL,
            grant_id TEXT UNIQUE NOT NULL REFERENCES nico_review_grants(grant_id),
            expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE
        )""")


def _roster(host, plan):
    from scripts import ordinary_architecture_study as study

    roster = _ROSTER
    require(type(roster) is Roster and _utc(roster.expires_at) and type(roster.members) is tuple
            and type(roster.producer_ids) is tuple and roster.producer_ids
            and all(_principal(value) for value in roster.producer_ids)
            and len(roster.members) == len(_ROLES))
    people = study._participants(plan, host.pins)
    keys = {role: key for role, _, key in roster.members}
    require(keys.keys() == set(_ROLES)
            and all(people[role] == person for role, person, _ in roster.members)
            and set(roster.producer_ids).isdisjoint(people[role] for role in _ROLES))
    keys["custodian"] = host.pins.owner_key
    all_keys = (*keys.values(), host.pins.reviewer_key, host.pins.issuer_key)
    require(all(map(_key, all_keys)) and len(set(all_keys)) == len(all_keys))
    body = {"version": _PARTICIPANTS, "people": people, "bindings": host.bindings,
            "keys": {role: key.hex() for role, key in keys.items()},
            "producers": roster.producer_ids, "expires_at": roster.expires_at.isoformat()}
    return decision._commitment(body), people, keys


def _plan_message(root, pin, slot):
    require(slot in ("owner", "reviewer"))
    return b"nico.architecture-study-plan.v1\0" + _encode([root, pin, slot])


def plan_message(host, plan, slot):
    """Coordinates for independent signers, using release code outside request handling."""
    from scripts import ordinary_architecture_study as study

    host._check()
    require(type(plan) is study.StudyPlan)
    return _plan_message(study._revision(plan), _roster(host, plan)[0], slot)


class _Authority:
    def __init__(self, app, store):
        self.app = app
        self.store = store
        self.host = self.scoring = None
        self.local = local()
        self.runs = {}

    def _current(self):
        from scripts.ordinary_reviewer_enrollment_v1 import _store

        require(self is decision._AUTHORITY and _store(self.app) is self.store)

    def study_context(self):
        from scripts import ordinary_architecture_study as study

        self._current()
        self.host._check()
        require(self.binding is _STUDY and self.plan is study._PLAN and self.roster is _ROSTER)
        pin, people, keys = _roster(self.host, self.plan)
        require(pin == self.pin and people == self.people and keys == self.keys)
        return self

    def current_participants(self, transaction, *, root, scope_sha256):
        self.study_context()
        require(root == self.root and policy._digest(scope_sha256))
        tx = self.host._local.transaction
        require(tx.cursor is transaction)
        transaction.execute("""SELECT expires_at FROM nico_architecture_rosters
            WHERE root=%s AND roster_sha256=%s AND NOT revoked AND expires_at > clock_timestamp()
            AND owner_binding=%s AND reviewer_binding=%s FOR SHARE""",
            (root, self.pin, self.host.bindings["owner"], self.host.bindings["reviewer"]))
        row = transaction.fetchone()
        require(row and row[0] == self.roster.expires_at and datetime.now(UTC) < row[0])
        tx.limit(self.roster.expires_at)
        return dict(self.people)

    @contextmanager
    def batch(self, documents):
        """Hold private bytes only for one synchronous authorized advance."""
        require(type(documents) is tuple and all(type(d) is SignedInput for d in documents)
                and not hasattr(self.local, "inputs"))
        pending = {(d.role, d.name): d for d in documents}
        require(len(pending) == len(documents))
        self.local.inputs = pending
        try:
            yield
        finally:
            del self.local.inputs

    def read(self, *, head, role, name, standing, scope_sha256, purpose):
        from scripts import ordinary_reviewer_enrollment_v1 as enrollment

        self.study_context()
        item = self.local.inputs.pop((role, name), None)
        if item is None:
            return None
        if type(item.body) is not bytes or not item.body or policy._sha(item.body) != item.digest:
            raise _InvalidInput
        with enrollment._decision_boundary(self.host.pins) as tx:
            require(enrollment._standing(self.host.pins, tx.pair[1].digest, purpose=purpose,
                                         scope_sha256=scope_sha256) == standing)
            people = self.current_participants(tx.cursor, root=self.root, scope_sha256=scope_sha256)
            grant = tx.authorized(purpose, scope_sha256)
        try:
            _verify(self.keys[role], item.signature, root=self.root, roster_sha256=self.pin, head=head,
                    purpose=purpose, scope=scope_sha256, grant_id=grant.grant_id, role=role,
                    principal=people[role], name=name, digest=item.digest, recorded_at=item.recorded_at)
        except Exception:
            raise _InvalidInput from None
        return decision.Attestation(name, role, people[role], head, item.recorded_at,
                                    people[role] not in self.roster.producer_ids, item.digest, item.body)

    def _live_grant(self, host, run, *, report=None):
        from scripts import ordinary_reviewer_enrollment_v1 as enrollment
        from scripts import ordinary_reviewer_sessions_v1 as sessions

        self._current()
        pin = self.scoring
        release = policy._RELEASE
        require(pin is _SCORING and type(pin) is AcceptanceProof and policy._digest(run)
                and host is sessions._INSTANCE and host.app is self.app and host.store is self.store)
        payload = _verify_acceptance(release, pin)
        auth = release.authentication
        # The original phase grant may have expired. Its durable committed
        # receipt is separate from the new pair's live, exact run grant.
        # A delivery reader may hold a canonical run lock. Do not wait on
        # a session writer that could itself be waiting for that run.
        with host.transaction(nonblocking=True, report=report) as tx:
            cur, pair = tx.cursor, tx.pair
            enrollment._standing(host.pins, pair[1].digest, purpose=decision.RUN, scope_sha256=run)
            grant = tx.authorized(decision.RUN, run)
            grant_id, expiry = grant.grant_id, grant.expiry
            cur.execute("""SELECT r.expires_at
                FROM nico_architecture_rosters r
                JOIN nico_review_heads h ON h.root=r.root
                JOIN nico_review_decisions d ON d.root=r.root AND d.receipt=h.head
                JOIN nico_review_outputs o ON o.receipt=d.receipt
                WHERE r.root=%s AND r.roster_sha256=%s AND h.position_index=%s
                  AND d.receipt=%s AND d.previous=%s AND d.phase='approval' AND NOT d.claim
                  AND d.grant_id=%s AND d.recorded_at=%s
                  AND o.audience_sha256=%s AND o.payload_sha256=%s
                  AND NOT r.revoked AND r.owner_binding=%s AND r.reviewer_binding=%s
                  AND clock_timestamp() < LEAST(%s,r.expires_at)
                FOR SHARE NOWAIT""", (pin.root, pin.roster_sha256, len(outbox._FLOW), pin.receipt,
                                      auth.study_sha256, pin.grant_id, pin.committed_at,
                                      outbox._audience("custodian", pin.custodian), payload,
                                      pair[0].binding, pair[1].binding, expiry))
            row = cur.fetchone()
            require(row is not None and cur.fetchone() is None)
            deadline = min(expiry, row[0].astimezone(UTC))
            tx.limit(deadline)
        self._current()
        require(release is policy._RELEASE and pin is _SCORING and self.scoring is pin)
        return grant_id, deadline

    def authorized_run(self, *, acceptance, run, nonce, report=None):
        pin, release = self.scoring, policy._RELEASE
        require(type(nonce) is bytes and len(nonce) == 32 and decision.acceptance(release) == acceptance)
        with _LOCK:
            delegation = self.runs.get(run)
        if delegation is None:
            return None
        owner_pid, host, handle, grant_id, expiry = delegation
        require(owner_pid == os.getpid() and datetime.now(UTC) < expiry)
        # Capture/scoring run in their own worker threads. Only the opaque
        # handle explicitly delegated to this grant can enter that scope.
        current = getattr(host._local, "reviewer", None)
        require(current is None or current is handle)
        with host.reviewing(handle) if current is None else nullcontext():
            require(self._live_grant(host, run, report=report) == (grant_id, expiry))
        # An issuer still holds the database authority through commit. Never
        # queue behind a process-wide study or scoring reconfiguration here.
        require(_LOCK.acquire(blocking=report is None))
        try:
            require(self.runs.get(run) is delegation and release is policy._RELEASE
                    and pin is _SCORING and self.scoring is pin)
        finally:
            _LOCK.release()
        return decision.RunAuthorization(acceptance, run, nonce, datetime.now(UTC), expiry)

    def complete_batch(self):
        return not self.local.inputs


def _authority(app):
    from scripts.ordinary_reviewer_enrollment_v1 import _store

    store = _store(app)
    active = decision._AUTHORITY
    require(active is None or type(active) is _Authority and active.app is app and active.store is store)
    return active or _Authority(app, store)


def _storage_status(store):
    try:
        with db.locked(store, maintenance=True) as cur:
            cur.execute("""SELECT root, roster_sha256, owner_binding, reviewer_binding,
                           grant_id, expires_at, revoked FROM nico_architecture_rosters LIMIT 0""")
    except Exception as exc:
        if getattr(exc, "sqlstate", None) in ("42P01", "42703"):
            return "architecture_roster_schema_required"
        return "architecture_roster_storage_unavailable"
    return None


def open_scoring(app) -> str:
    """Bind only the release-approved package, not a caller-supplied authority."""
    if policy._RELEASE is None:
        return "architecture_scoring_release_unconfigured"
    if _SCORING is None:
        return "architecture_acceptance_proof_unconfigured"
    try:
        with _LOCK:
            approved = policy._verified_release(policy._RELEASE)
            require(approved is not None and approved.acceptance_sha256 and approved.active(datetime.now(UTC)))
            source = _authority(app)
            if reason := _storage_status(source.store):
                return reason
            require(source.scoring is None or source.scoring is _SCORING)
            source.scoring = _SCORING
            decision._AUTHORITY = source
        return "architecture_live_run_grant_required"
    except Exception:
        return "architecture_scoring_release_unverified"


def open_study(host) -> str:
    """Compose with the initialized private host without enrolling identities."""
    if _ROSTER is None:
        return "architecture_roster_unconfigured"
    from scripts import ordinary_architecture_study as study

    binding = _STUDY
    if binding is None:
        return "architecture_study_plan_unconfigured"
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        with _LOCK:
            host._check()
            require(type(binding) is SignedPlan and type(binding.plan) is study.StudyPlan
                    and (study._PLAN is None or study._PLAN is binding.plan))
            root = study._revision(binding.plan)
            roster = _ROSTER
            pin, people, keys = _roster(host, binding.plan)
            for slot in ("owner", "reviewer"):
                signature = getattr(binding, slot + "_signature")
                key = getattr(host.pins, slot + "_key")
                require(type(signature) is bytes and len(signature) == 64)
                Ed25519PublicKey.from_public_bytes(key).verify(signature, _plan_message(root, pin, slot))
            source = _authority(host.app)
            require(source.store is host.store and binding is _STUDY and roster is _ROSTER)
            if reason := _storage_status(source.store):
                return reason
            if source.host is not None:
                require(source.study_context().host is host and source.root == root and source.pin == pin)
            else:
                source.binding, source.plan, source.roster = binding, binding.plan, roster
                source.root, source.pin, source.people, source.keys = root, pin, people, keys
                source.host = host
                study._PLAN = binding.plan
                decision._AUTHORITY = source
        return "architecture_participant_grant_required"
    except study.review.SourceError as exc:
        return exc.reason
    except Exception:
        return "architecture_study_binding_unverified"


def participant_scope():
    """Coordinates for the existing pair's grant_messages and authorize calls."""
    source = decision._AUTHORITY
    require(type(source) is _Authority and source.host is not None)
    source.study_context()
    return _PARTICIPANTS, decision._commitment([_PARTICIPANTS, source.root, source.pin])


def enroll_participants():
    """Commit the approved roster once. A revoked root can never be reopened."""
    from scripts import ordinary_reviewer_enrollment_v1 as enrollment

    purpose, scope = participant_scope()
    source = decision._AUTHORITY
    pins = source.host.pins
    with enrollment._decision_boundary(pins) as tx:
        enrollment._standing(pins, tx.pair[1].digest, purpose=purpose, scope_sha256=scope)
        grant = tx.authorized(purpose, scope)
        tx.cursor.execute("""INSERT INTO nico_architecture_rosters
            (root, roster_sha256, owner_binding, reviewer_binding, grant_id, expires_at)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (source.root, source.pin, source.host.bindings["owner"], source.host.bindings["reviewer"],
             grant.grant_id, source.roster.expires_at))
        require(tx.cursor.rowcount == 1)
        source.current_participants(tx.cursor, root=source.root, scope_sha256=scope)


def withdraw_participants(app, *, root):
    """Deny-only private operation, including after the study host has stopped."""
    from scripts.ordinary_reviewer_enrollment_v1 import _store

    require(policy._digest(root))
    with db.locked(_store(app)) as cur:
        cur.execute("UPDATE nico_architecture_rosters SET revoked=TRUE WHERE root=%s", (root,))
        require(cur.rowcount == 1)
        cur.execute("""UPDATE nico_review_outputs o SET payload=NULL FROM nico_review_decisions d
                       WHERE d.root=%s AND d.receipt=o.receipt AND o.payload IS NOT NULL""", (root,))


def bind_run(host, *, run):
    """Delegate one already signed run digest to this process's scoring workers."""
    source = decision._AUTHORITY
    require(type(source) is _Authority)
    release = policy._RELEASE
    approved = policy._verified_release(release)
    require(approved and approved.acceptance_sha256 and approved.active(datetime.now(UTC)))
    reviewer = host._pair()[1]
    grant_id, expiry = source._live_grant(host, run)
    with _LOCK:
        now = datetime.now(UTC)
        require(source is decision._AUTHORITY and release is policy._RELEASE
                and source.scoring is _SCORING and approved.active(now) and now < expiry)
        source.runs = {k: v for k, v in source.runs.items() if now < v[-1] and v[2] is reviewer.handle}
        source.runs[run] = (os.getpid(), host, reviewer.handle, grant_id, expiry)
