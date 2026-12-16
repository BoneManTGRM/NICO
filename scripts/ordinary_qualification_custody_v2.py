"""Private qualification only. No binding, login, enrollment or schema install here.

The release owner binds VERIFIER as the existing qualification Custody and
supplies the protected authority out of band. Never accept either from intake.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from os import getpid
from secrets import token_bytes
from threading import current_thread
from typing import Callable, Protocol

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico import declared_python_release_v2 as release
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_reviewer_sessions_v1 as review


class ProtectedAuthority(Protocol):
    """Existing evidence owner's private interface, never a requester callback.

    The issuer must authenticate standing, time, purpose and revocation for
    original signed events, including outside the private writing session.
    No fallback to an opener that cannot run the guard at its own boundary.
    """

    def authenticate(self, signed: bytes) -> q.VerifiedEvent: ...
    def source_identity(self, original_salted_preimage: bytes) -> dict: ...
    def reconcile_history(self, *, request: bytes) -> bytes:
        """Return the original authenticated continuity event, never a flag.

        Under the withdrawal lock, match the active primary and both complete
        histories outside its restore domain. Reject unknown or forked state.
        'reserve' and 'transfer' must durably fence that operation exactly once
        across restores, even if the caller's transaction never commits. Bind
        'retain' to the provisional digest only. 'pending' requires a later
        committed readback and an unspent transfer. 'accepted' and 'use'
        require a matching spent transfer and current standing, never a refund.
        """
        ...
    def open_guarded_once(self, *, source_sha256: str, oracle_sha256: str,
                          release_sha256: str, claim_sha256: str,
                          history_request: bytes,
                          before_disclosure: Callable[[bytes], None]) -> tuple[bytes, bytes]:
        """Match the reservation and fence disclosure once under the same lock.
        After all waits, pass its authenticated event to before_disclosure
        synchronously and disclose immediately on success without unlocking.
        Exceptions permanently deny that opening.
        """
        ...


@dataclass(frozen=True, repr=False, slots=True)
class Binding:
    host_release: review.Release
    authority: ProtectedAuthority
    natural_principal: str
    freeze_principal: str
    release_principal: str
    acceptance_principal: str
    database: str
    writer_oid: int
    owner_oid: int
    opening_oid: int
    result_oid: int
    opener_principal: str
    # Authenticated primary/service/profile + restore epoch, and separate
    # callback-bound authority record. Never supplied by the candidate.
    inventory_sha256: str
    authorization_sha256: str


_BINDING: Binding | None = None
_DENIED = "private_qualification_custody_unavailable"


def _pin():
    pin = _BINDING
    require(type(pin) is Binding and q._CUSTODY is VERIFIER
            and type(pin.host_release) is review.Release and pin.host_release is review._RELEASE
            and pin.host_release.controlled_release_root == release.ROOT
            and pin.authority is not VERIFIER
            and all(type(p) is str and p and p.strip() == p for p in
                    (pin.natural_principal, pin.freeze_principal, pin.release_principal,
                     pin.acceptance_principal, pin.database, pin.opener_principal))
            and pin.natural_principal not in (pin.release_principal, pin.opener_principal)
            and c.identifier(pin.inventory_sha256) and c.identifier(pin.authorization_sha256)
            and pin.inventory_sha256 != pin.authorization_sha256
            and all(callable(getattr(pin.authority, name, None))
                    and getattr(type(pin.authority), name, None) is not getattr(ProtectedAuthority, name)
                    for name in ("authenticate", "open_guarded_once", "source_identity", "reconcile_history")))
    return pin


def _transaction():
    pin = _pin()
    host = review._INSTANCE
    require(type(host) is review._Host and host.release is pin.host_release
            and host.natural_profile is None and host.handoff is None
            and getattr(host.app.state, "ordinary_origin_handoff", None) is None)
    tx = host._local.transaction
    require(tx.host is host and type(tx) is review._Transaction)
    return tx, pin


def _storage(cur, pin):
    """Pin the existing primary, effective role and permanent append-only objects."""
    require(all(type(v) is int and v > 0 for v in
                (pin.writer_oid, pin.owner_oid, pin.opening_oid, pin.result_oid))
            and pin.writer_oid != pin.owner_oid and pin.opening_oid != pin.result_oid)
    cur.execute("""SELECT t.oid, t.relname
                   FROM pg_catalog.pg_class t
                   JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace
                   JOIN pg_catalog.pg_roles w ON w.rolname=current_user
                   JOIN pg_catalog.pg_roles o ON o.oid=t.relowner
                   WHERE current_database()=%s AND NOT pg_is_in_recovery()
                     AND current_user=session_user AND w.oid=%s AND o.oid=%s
                     AND NOT (w.rolsuper OR w.rolbypassrls OR w.rolcreaterole OR o.rolcanlogin
                              OR o.rolsuper OR o.rolbypassrls)
                     AND NOT EXISTS (SELECT FROM pg_catalog.pg_auth_members
                                     WHERE member=w.oid OR roleid IN (w.oid,o.oid))
                     AND n.nspname='nico_qualification_private_v2' AND n.nspowner=o.oid
                     AND t.oid IN (%s,%s) AND t.relpersistence='p' AND t.relkind='r'
                     AND NOT t.relrowsecurity AND NOT t.relhasrules AND NOT t.relhassubclass
                     AND NOT EXISTS (SELECT FROM pg_catalog.pg_trigger WHERE tgrelid=t.oid AND NOT tgisinternal)
                     AND NOT EXISTS (SELECT FROM pg_catalog.pg_attribute WHERE attrelid=t.oid AND attacl IS NOT NULL)
                     AND NOT EXISTS (SELECT FROM aclexplode(n.nspacl) a WHERE a.grantee<>o.oid
                         AND (a.grantee<>w.oid OR a.privilege_type<>'USAGE' OR a.is_grantable))
                     AND NOT EXISTS (SELECT FROM aclexplode(t.relacl) a WHERE a.grantee<>o.oid
                         AND (a.grantee<>w.oid OR a.privilege_type NOT IN ('SELECT','INSERT') OR a.is_grantable))
                     AND has_schema_privilege(n.oid,'USAGE')
                     AND has_table_privilege(t.oid,'SELECT') AND has_table_privilege(t.oid,'INSERT')
                     AND NOT has_table_privilege(t.oid,'UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
                     AND EXISTS (SELECT FROM pg_catalog.pg_index i JOIN pg_catalog.pg_attribute a
                         ON a.attrelid=t.oid AND a.attnum=i.indkey[0]
                         WHERE i.indrelid=t.oid AND i.indisprimary AND i.indisvalid
                           AND i.indisready AND i.indimmediate AND i.indnkeyatts=1
                           AND a.attname=CASE t.relname WHEN 'opening' THEN 'source_sha256' ELSE 'slot' END)
                   """, (pin.database, pin.writer_oid, pin.owner_oid, pin.opening_oid, pin.result_oid))
    require(set(cur.fetchall()) == {(pin.opening_oid, "opening"), (pin.result_oid, "result")})


@dataclass(frozen=True, slots=True, repr=False)
class _Slot:
    pin: Binding
    events: q.Evidence
    plan: bytes
    receipt: str
    grant: str
    audience: str
    key: str
    claim: str

    def fields(self):
        return (q.SOURCE_COMMITMENT, q.ORACLE_COMMITMENT, release.ROOT, release.PLAN,
                self.receipt, c.digest(self.events.release_receipt), self.grant,
                self.audience, self.key, self.claim, 1)


def _current(key):
    tx, pin = _transaction()
    state = tx.qualification_slot
    require(type(state) is _Slot and state.pin is pin and key == state.key
            and state.audience == release.sessions.outbox._audience("custodian", tx.pair[0].binding))
    purpose, receipt = release.grant_scope(release.STEPS[3], state.events)
    require(receipt == state.receipt and tx.authorized(purpose, receipt).grant_id == state.grant)
    tx.finish()
    return tx, state


def _claim(cur, state):
    cur.execute("""SELECT source_sha256,oracle_sha256,root,plan_sha256,receipt,release_sha256,
                          grant_id,audience_sha256,slot,claim_sha256,attempt,continuation_sha256
                   FROM nico_qualification_private_v2.opening
                   WHERE source_sha256=%s OR oracle_sha256=%s OR slot=%s""",
                (q.SOURCE_COMMITMENT, q.ORACLE_COMMITMENT, state.key))
    rows = cur.fetchall()
    if not rows:
        return None
    require(len(rows) == 1 and rows[0][:-1] == state.fields() and c.identifier(rows[0][-1]))
    return rows[0][-1]


def _request(pin, action, **fields):
    tx, binding = _transaction()
    require(pin is binding and len(tx.grants) == 1)
    grant = next(iter(tx.grants.values()))
    return c.encode(dict(action=action, nonce=token_bytes(32).hex(), scope=q.SCOPE,
                         authorization_scope=[grant.purpose, grant.scope, grant.grant_id],
                         inventory=pin.inventory_sha256, authorization=pin.authorization_sha256,
                         opener=pin.opener_principal, database=pin.database, writer=pin.writer_oid,
                         owner=pin.owner_oid, opening=pin.opening_oid, result_table=pin.result_oid,
                         **fields))


def _challenge(state, action, continuation=None, result=None):
    """Bind one live decision to the complete claim and physical archive."""
    require(action in ("vacant", "reserve", "disclose", "retain", "pending", "transfer", "accepted")
            and (continuation is None if action == "vacant" else c.identifier(continuation))
            and (c.identifier(result) if action in ("retain", "pending", "transfer", "accepted") else result is None))
    return _request(state.pin, action, claim=state.fields(), continuation=continuation, result=result)


def _verify_history(tx, pin, request, signed):
    # An empty primary or a replayed inventory cannot establish continuity.
    require(pin is _pin() and type(signed) is bytes and 0 < len(signed) <= 262144)
    event = pin.authority.authenticate(signed)
    require(type(event) is q.VerifiedEvent and type(event.principal) is str and event.principal == pin.opener_principal
            and type(event.claims) is dict and type(event.recorded_at) is datetime
            and event.recorded_at.tzinfo is UTC)
    claims = event.claims
    require(set(claims) == {"purpose", "request_sha256", "claims_sha256", "withdrawals_sha256", "expires_at"}
            and claims["purpose"] == "nico.qualification.continuity.v1"
            and claims["request_sha256"] == c.digest(request)
            and c.identifier(claims["claims_sha256"]) and c.identifier(claims["withdrawals_sha256"]))
    expires = c.utc(claims["expires_at"])
    current, binding = _transaction()
    require(event.recorded_at <= datetime.now(UTC) < expires and current is tx and binding is pin)
    tx.limit(expires)
    tx.finish()
    require(pin is _pin())


def _reconcile(tx, state, action, continuation=None, result=None):
    request = _challenge(state, action, continuation, result)
    signed = state.pin.authority.reconcile_history(request=request)
    _verify_history(tx, state.pin, request, signed)


def _slot(pin, events, plan, grant, audience):
    chain = release._chain(3, events)
    key = c.digest(c.encode([release.ROOT, chain[-1], grant, audience]))
    claim = release._opening_commitment(chain, (grant,), audience, key, events)
    return _Slot(pin, events, plan, chain[-1], grant, audience, key, claim)


def _pending(cur, state):
    """The sole original, still unconsumed and addressed to this recipient."""
    # _current already locks the exact grant. Match the deadline _advance
    # stored before asking the authority to irreversibly fence delivery.
    cur.execute("""SELECT d.grant_id,o.audience_sha256,o.payload_sha256,o.payload,
                          o.consumed_at IS NULL AND d.expires_at>clock_timestamp()
                   FROM nico_review_outputs o JOIN nico_review_decisions d USING (receipt)
                   JOIN nico_review_grants g ON g.grant_id=d.grant_id
                       AND g.expires_at=d.expires_at AND g.revoked IS FALSE
                   WHERE d.root=%s AND d.receipt=%s AND d.phase=%s AND NOT d.claim FOR UPDATE OF o""",
                (release.ROOT, state.receipt, release.STEPS[3]))
    rows = cur.fetchall()
    require(len(rows) == 1)
    grant, audience, digest, raw, live = rows[0]
    require(live is True and (grant, audience) == (state.grant, state.audience)
            and type(raw) in (bytes, memoryview) and 0 < len(raw) <= 262144
            and c.digest(bytes(raw)) == digest)
    return bytes(raw)


class _Permit:
    """Process-local continuation. Only its commitment is stored. Never restored."""
    def __init__(self, pin):
        self._pin = pin
        self._pid = getpid()
        self._thread = current_thread()
        self._value = token_bytes(32)

    def __reduce_ex__(self, protocol):
        raise TypeError("opening continuation is not serializable")

    def spend(self, expected):
        raw, self._value = self._value, None
        require(type(raw) is bytes and c.digest(raw) == expected and self._pin is _pin()
                and self._pid == getpid() and self._thread is current_thread())


class ProtectedCustody:
    @review._private(_DENIED)
    def authenticate(self, signed):
        pin = _pin()
        require(self is VERIFIER and type(signed) is bytes and 0 < len(signed) <= 262144)
        event = pin.authority.authenticate(signed)
        require(pin is _pin() and type(event) is q.VerifiedEvent)
        purpose = event.claims["purpose"]
        principals = dict(zip(release.STEPS[1:], (pin.natural_principal, pin.freeze_principal,
                                                  pin.release_principal, pin.acceptance_principal), strict=True))
        require(purpose in principals and event.principal == principals[purpose])
        return event

    @review._private(_DENIED)
    def require_result_slot(self, *, root, receipt, grant_id, audience_sha256, events, plan):
        tx, pin = _transaction()
        require(self is VERIFIER and root == release.ROOT and c.digest(plan) == release.PLAN
                and not hasattr(tx, "qualification_slot"))
        _storage(tx.cursor, pin)
        state = _slot(pin, events, plan, grant_id, audience_sha256)
        require(receipt == state.receipt)
        tx.qualification_slot = state
        _current(state.key)
        return state.key

    @review._private(_DENIED)
    def claim_once(self, *, slot, claim_sha256):
        tx, state = _current(slot)
        require(self is VERIFIER and claim_sha256 == state.claim)
        permit = _Permit(state.pin)
        # Same commit as the spent head. A conflict never returns a permit.
        tx.cursor.execute("""INSERT INTO nico_qualification_private_v2.opening
            (source_sha256,oracle_sha256,root,plan_sha256,receipt,release_sha256,grant_id,
             audience_sha256,slot,claim_sha256,attempt,continuation_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                          (*state.fields(), c.digest(permit._value)))
        require(tx.cursor.rowcount == 1 and _claim(tx.cursor, state) == c.digest(permit._value))
        # A failed or uncertain local commit must never refund this reservation.
        _reconcile(tx, state, "reserve", c.digest(permit._value))
        return permit

    @contextmanager
    def guard_opening(self, *, claim_sha256, release_sha256, before_open, permit):
        tx, _ = _transaction()
        _, state = _current(tx.qualification_slot.key)
        require(self is VERIFIER and type(permit) is _Permit and not hasattr(tx, "qualification_open")
                and claim_sha256 == state.claim and release_sha256 == c.digest(state.events.release_receipt))
        continuation = _claim(tx.cursor, state)
        permit.spend(continuation)
        tx.qualification_continuation = continuation
        tx.qualification_open = before_open
        try:
            yield
            require(tx.qualification_open is None and tx.qualification_identity is None)
        finally:
            tx.qualification_open = tx.qualification_identity = tx.qualification_continuation = None

    @review._private(_DENIED)
    def open_once(self, release_sha256):
        tx, pin = _transaction()
        _, state = _current(tx.qualification_slot.key)
        before = tx.qualification_open
        require(self is VERIFIER and callable(before) and type(release_sha256) is str
                and release_sha256 == c.digest(state.events.release_receipt))
        tx.qualification_open = None
        active, calls, checked = True, 0, False
        request = _challenge(state, "disclose", tx.qualification_continuation)

        def boundary(signed):
            nonlocal calls, checked
            calls += 1
            require(active and calls == 1 and _transaction()[0] is tx)
            _verify_history(tx, pin, request, signed)
            # Reauthenticate all three signed events after the last owner wait.
            chain = q._chronology(self, state.events, c.document(state.plan, release.PLAN), release.PLAN)
            require(chain["release_sha256"] == release_sha256
                    and _claim(tx.cursor, state) == tx.qualification_continuation)
            release._position(tx.cursor, release._chain(3, state.events), opening=state.claim)
            require(self.read_result(slot=state.key) is None)
            tx.cursor.execute("SELECT 1 FROM nico_review_outputs WHERE receipt=%s", (state.receipt,))
            require(tx.cursor.fetchone() is None)
            _current(state.key)
            before(release_sha256)
            checked = True

        try:
            source, oracle = pin.authority.open_guarded_once(
                source_sha256=q.SOURCE_COMMITMENT, oracle_sha256=q.ORACLE_COMMITMENT,
                release_sha256=release_sha256, claim_sha256=state.claim,
                history_request=request, before_disclosure=boundary)
        finally:
            active = False
        require(calls == 1 and checked and _current(state.key)[0] is tx)
        release._pinned("source", source, q.SOURCE_COMMITMENT)
        release._pinned("oracle", oracle, q.ORACLE_COMMITMENT)
        tx.qualification_identity = q.SOURCE_COMMITMENT
        return source, oracle

    @review._private(_DENIED)
    def source_identity(self, original_salted_preimage):
        tx, pin = _transaction()
        require(self is VERIFIER and type(original_salted_preimage) is bytes
                and tx.qualification_identity == c.digest(original_salted_preimage))
        tx.qualification_identity = None
        _current(tx.qualification_slot.key)
        return pin.authority.source_identity(original_salted_preimage)

    @review._private(_DENIED)
    def read_result(self, *, slot):
        return self._read_result(slot, provisional=False)

    def _read_result(self, slot, *, provisional):
        tx, state = _current(slot)
        require(self is VERIFIER)
        cur = tx.cursor
        cur.execute("SELECT head,position_index FROM nico_review_heads WHERE root=%s FOR UPDATE",
                    (release.ROOT,))
        head, index = cur.fetchone()
        prior = _claim(cur, state)
        if index in (3, release._SPENT):
            if index == 3:
                require(head == release._chain(3, state.events)[2] and prior is None)
                _reconcile(tx, state, "vacant")
            else:
                require(head == state.claim and prior is not None)
            cur.execute("SELECT 1 FROM nico_qualification_private_v2.result WHERE slot=%s", (slot,))
            require(cur.fetchone() is None)
            return None
        require(prior is not None and (head, index) == (state.receipt, 4))
        pending = _pending(cur, state)
        cur.execute("""SELECT original, original_sha256 FROM nico_qualification_private_v2.result
                       WHERE slot=%s""", (slot,))
        rows = cur.fetchall()
        require(len(rows) == 1)
        raw, digest = rows[0]
        require(type(raw) in (bytes, memoryview) and bytes(raw) == pending
                and c.digest(bytes(raw)) == digest)
        _reconcile(tx, state, "retain" if provisional else "pending", prior, digest)
        _current(slot)
        return bytes(raw)

    @review._private(_DENIED)
    def fence_transfer(self, *, slot, retained):
        tx, state = _current(slot)
        require(self is VERIFIER and type(retained) is bytes and retained == _pending(tx.cursor, state))
        _reconcile(tx, state, "transfer", _claim(tx.cursor, state), c.digest(retained))

    @review._private(_DENIED)
    def retain_result_once(self, *, slot, original):
        tx, state = _current(slot)
        require(self is VERIFIER and _claim(tx.cursor, state) is not None
                and type(original) is bytes and original == _pending(tx.cursor, state))
        tx.cursor.execute("""INSERT INTO nico_qualification_private_v2.result
                             (slot,original_sha256,original) VALUES (%s,%s,%s)
                             ON CONFLICT (slot) DO NOTHING""", (slot, c.digest(original), original))
        require(self._read_result(slot, provisional=True) == original)

    @review._private(_DENIED)
    def require_current_acceptance(self, *, cursor, receipt, result, qualification):
        """Reconcile the accepted history under the separate start grant.

        This read never needs raw archive access or consumes a transfer.
        """
        tx, pin = _transaction()
        require(self is VERIFIER and tx.cursor is cursor and len(tx.grants) == 1
                and all(c.identifier(value) for value in (receipt, result, qualification)))
        purpose, scope = next(iter(tx.grants))
        require(purpose == release.START)
        tx.authorized(purpose, scope)
        request = _request(pin, "use", root=release.ROOT, plan=release.PLAN, receipt=receipt,
                           result=result, qualification=qualification)
        _verify_history(tx, pin, request, pin.authority.reconcile_history(request=request))

    @review._private(_DENIED)
    def require_archived_acceptance(self, *, events, scope):
        """Check the consumed commitment under the separate acceptance grant.

        Never return a payload or turn acceptance into a second transfer.
        """
        tx, pin = _transaction()
        archive = q._RETAINED
        require(self is VERIFIER and type(archive) is q.Retained and archive.events == events
                and archive.plan_sha256 == release.PLAN and c.digest(archive.plan) == release.PLAN
                and c.digest(archive.result) == archive.result_sha256)
        purpose, receipt = release.grant_scope(release.STEPS[4], events)
        require(receipt == scope)
        tx.authorized(purpose, scope)
        cur = tx.cursor
        release._durable_transaction(cur)
        _storage(cur, pin)
        audience = release.sessions.outbox._audience("custodian", tx.pair[0].binding)
        cur.execute("""SELECT d.grant_id,o.audience_sha256,o.payload_sha256,
                              o.consumed_at IS NOT NULL AND o.payload IS NULL
                       FROM nico_review_decisions d JOIN nico_review_outputs o USING (receipt)
                       WHERE d.root=%s AND d.receipt=%s AND d.phase=%s AND NOT d.claim""",
                    (release.ROOT, release._chain(3, events)[-1], release.STEPS[3]))
        rows = cur.fetchall()
        require(len(rows) == 1 and rows[0][1:] == (audience, archive.result_sha256, True))
        state = _slot(pin, events, archive.plan, rows[0][0], audience)
        require(_claim(cur, state) is not None)
        cur.execute("""SELECT original_sha256,encode(sha256(original),'hex')
                       FROM nico_qualification_private_v2.result WHERE slot=%s""", (state.key,))
        require(cur.fetchall() == [(archive.result_sha256, archive.result_sha256)]
                and pin is _pin() and archive is q._RETAINED)
        _reconcile(tx, state, "accepted", _claim(cur, state), archive.result_sha256)
        tx.finish()


VERIFIER = ProtectedCustody()
