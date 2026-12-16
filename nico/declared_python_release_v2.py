"""Private, disabled-by-default v2 release operations on the existing review store.

No HTTP ingress, signing, trust installation or study approval. Only the
protected service can supply the existing authenticated session pair and Git
stores. Original inputs stay in custody. Persist their commitments, not copies.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico import ordinary_review_sessions_v1 as sessions

BUNDLE = "3a1a31e70eb0f6eba8e2b3a77469af63795e91c6b043a481576874617669abb6"
PLAN = "385038b6567a4be0fe8953e3a2cb1b315a6cc48c7e84a53a20dbf1acac582670"
ORIGINAL = "b764d27ede8cac1d332420cc11204b1584cb4f17"
TREE = "2661fd5ce6c57774f58d83c07cefe22b5b949d33"
BASE = "fa85f0eca1dde61ab9fa95322637f71616f8aa12"
ROOT = c.digest(c.encode([q.SCOPE, ORIGINAL, TREE, BASE, BUNDLE, PLAN, q.NATURAL, q.OPEN, q.INDEX]))
STEPS = ("verified_import", "natural_source_only", "qualification_freeze",
         "first_reserved_release", "qualification_result")
START = c.POLICY + ".start"
PURPOSES = frozenset(c.POLICY + "." + phase for phase in (*STEPS, "start"))
NEXT = ("original replay bundle", "signed natural-source attestation", "signed custody freeze",
        "authorized first-release receipt", "signed qualification result", "separate adoption")


@dataclass(frozen=True, slots=True, repr=False)
class Package:
    replay_store: Path
    bundle: bytes
    plan: bytes
    inputs: q.Inputs


@dataclass(frozen=True, slots=True)
class Transition:
    phase: str
    receipt: str
    required: str


def _pinned(name, raw, expected):
    c.require(type(raw) is bytes and raw, "missing " + name)
    c.require(c.digest(raw) == expected, "changed " + name)


def _original(store, plan):
    git = q.readers.git
    current = ORIGINAL
    for _ in range(4):
        raw = git._git(store, "cat-file", "commit", current)
        git._verify("commit", current, raw)
        header = raw.split(b"\n\n", 1)[0].splitlines()
        parents = [line[7:] for line in header if line.startswith(b"parent ")]
        c.require(len(parents) == 1, "unexpected replay history")
        current = parents[0].decode("ascii")
    c.require(current == BASE, "wrong replay base")
    git._verify("commit", BASE, git._git(store, "cat-file", "commit", BASE))
    inventory = git.read_inventory(store, ORIGINAL, TREE)
    pins = {name.replace(".", "/") + ".py": digest for name, digest in plan["files"].items()}
    for path, data in git.read_members(store, inventory, set(pins), max_bytes=2**20):
        _pinned(path, data, pins.pop(path))
    c.require(not pins, "incomplete replay reader set")


def _verify(packet):
    c.require(type(packet) is Package, "missing release package")
    _pinned("original replay bundle", packet.bundle, BUNDLE)
    _pinned("frozen plan", packet.plan, PLAN)
    data = packet.inputs
    c.require(type(data) is q.Inputs, "missing case inventory")
    _pinned("natural capture", data.capture, q.NATURAL)
    _pinned("controlled case index", data.index, q.INDEX)
    _pinned("frozen open outcomes and sites", data.expectations, q.OPEN)
    plan = c.document(packet.plan, PLAN)
    _original(packet.replay_store, plan)
    for field, value in q.readers.readers().items():
        c.require(plan[field] == value, "changed " + field)
    c.require(plan["evaluator_sha256"] == q.evaluator_digest(), "changed evaluator")
    # Reconstruct exact manifests, witness, population and code before intake.
    return q._replay(data, packet.plan, PLAN)[0]


def _authenticate(packet, plan, events, step):
    if not step:
        return
    c.require(type(events) is q.Evidence, NEXT[step] + " missing")
    custody = q._CUSTODY
    row = plan["cases"]["conforming"]
    signed = q._event(custody, events.natural_signature, STEPS[1], capture_sha256=q.NATURAL,
                      commit_sha=q.readers.BASE, tree_sha=q.readers.TREE,
                      source_sha256=row["source_sha256"], witness_blob=row["witness_blob"])
    capture = c.document(packet.inputs.capture, q.NATURAL)
    c.require(datetime.fromisoformat(capture["capture_utc"]) <= signed, "pre-capture signature")
    if step >= 2:
        frozen = q._event(custody, events.freeze_receipt, STEPS[2], plan_sha256=PLAN,
                          natural_attestation_sha256=c.digest(events.natural_signature))
        c.require(max(signed, c.utc(plan["frozen_at"])) <= frozen, "premature freeze")
    if step >= 3:
        q._chronology(custody, events, plan, PLAN)
    if step == 4:
        retained = q._RETAINED
        c.require(type(retained) is q.Retained and retained.events == events
                  and retained.plan == packet.plan and retained.plan_sha256 == PLAN
                  and q.current_qualification() is not None, "signed qualification result missing")


def _chain(step, events):
    values = [ROOT]
    if step:
        c.require(type(events) is q.Evidence, "missing custody events")
        records = (events.natural_signature, events.freeze_receipt, events.release_receipt)
        for i, raw in enumerate(records, 1):
            if i > step:
                c.require(raw == b"", "premature custody event")
                continue
            c.require(type(raw) is bytes and 0 < len(raw) <= 262144, NEXT[i] + " missing")
            values.append(c.digest(raw))
    else:
        c.require(events is None, "import accepts no custody events")
    if step == 4:
        accepted = q.current_qualification()
        c.require(c.identifier(accepted), "missing verified archive")
        values.append(accepted)
    previous = ROOT
    chain = []
    for phase, value in zip(STEPS[:step + 1], values, strict=True):
        previous = c.digest(c.encode([ROOT, previous, phase, value]))
        chain.append(previous)
    return chain


def grant_scope(phase, events=None):
    """Purpose and exact scope for an existing grant. Creates no authority."""
    index = STEPS.index(phase)
    return c.POLICY + "." + phase, _chain(index, events)[-1]


@contextmanager
def _access(store, pair, purpose, scope, *, start_cursor=None):
    """Same host, detached signatures, fresh standing and withdrawal lock as private review."""
    from scripts import ordinary_reviewer_sessions_v1 as review

    host = review._INSTANCE
    sessions.require(type(host) is review._Host and host.store is store
                     and host.release.controlled_release_root == ROOT and purpose in PURPOSES
                     and (start_cursor is not None) == (purpose == START), "private v2 release unavailable")
    reason = None
    try:
        with host.transaction(nonblocking=start_cursor is not None, _start_cursor=start_cursor) as tx:
            sessions.require(tx.pair == pair)
            review.enrollment._standing(host.pins, pair[1].digest, purpose=purpose, scope_sha256=scope)
            grant = tx.authorized(purpose, scope)
            try:
                yield tx.cursor, (grant.grant_id, grant.expiry)
            except _EvidenceProblem as exc:
                reason = str(exc)
                raise
            tx.authorized(purpose, scope)
    except PermissionError:
        if reason is not None:
            raise ValueError(reason) from None
        raise


class _EvidenceProblem(ValueError):
    """Only input names and validation reasons may cross the private transaction boundary."""


def _review_inputs(packet, index, position, events):
    if position < index:
        raise _EvidenceProblem("missing " + NEXT[position])
    try:
        plan = _verify(packet)
    except ValueError as exc:
        # The bundle, capture and open cases are pinned before decoding.
        raise _EvidenceProblem(str(exc)) from None
    if index and q._CUSTODY is None:
        raise _EvidenceProblem("missing authorized evidence custodian verifier")
    try:
        _authenticate(packet, plan, events, index)
    except Exception:
        raise _EvidenceProblem("unverified " + NEXT[index]) from None


# A spent first opening with no committed output. Older versions also reject
# this position. No retry or cleanup operation may put it back at the freeze.
_SPENT = -2


def _position(cur, chain, *, opening=None):
    cur.execute("SELECT head,position_index FROM nico_review_heads WHERE root=%s FOR UPDATE", (ROOT,))
    head, position = cur.fetchone() or (ROOT, 0)
    if opening is not None:
        sessions.require(len(chain) == 4 and (head, position) == (opening, _SPENT))
        # Recheck the committed predecessor chain while holding the claim.
        head, position = chain[2], 3
    elif position == _SPENT:
        raise _EvidenceProblem("opening spent without committed result; custody reconciliation required")
    c.require(0 <= position <= len(STEPS), "corrupt release history")
    previous = ROOT
    for i in range(position):
        cur.execute("""SELECT receipt,phase FROM nico_review_decisions
                       WHERE root=%s AND previous=%s AND claim=FALSE""", (ROOT, previous))
        row = cur.fetchone()
        c.require(row and row[1] == STEPS[i] and (i >= len(chain) or row[0] == chain[i]),
                  "conflicting release evidence")
        previous = row[0]
    c.require(previous == head, "broken release head")
    return position


def _advance(cur, chain, grant, result, *, opening=None):
    index = len(chain) - 1
    sessions.require((opening is not None) == (index == 3) and (result is not None) == (index == 3))
    receipt = chain[-1]
    previous = chain[-2] if index else ROOT
    if not index:
        cur.execute("INSERT INTO nico_review_heads (root,head,position_index) VALUES (%s,%s,0)",
                    (ROOT, ROOT))
    cur.execute("""INSERT INTO nico_review_decisions
                   (receipt,root,previous,phase,claim,recorded_at,grant_id,expires_at)
                   VALUES (%s,%s,%s,%s,FALSE,clock_timestamp(),%s,%s)""",
                (receipt, ROOT, previous, STEPS[index], *grant))
    if result is not None:
        audience, body = result
        cur.execute("""INSERT INTO nico_review_outputs
                       (receipt,audience_sha256,payload_sha256,payload) VALUES (%s,%s,%s,%s)""",
                    (receipt, audience, c.digest(body), body))
        sessions.require(cur.rowcount == 1)
    expected = (opening, _SPENT) if opening is not None else (previous, index)
    cur.execute("""UPDATE nico_review_heads SET head=%s,position_index=%s
                   WHERE root=%s AND head=%s AND position_index=%s AND clock_timestamp()<%s""",
                (receipt, index + 1, ROOT, *expected, grant[1]))
    sessions.require(cur.rowcount == 1, "release transition interrupted")


def _result_archive(custody, scope, grant, audience, packet, events):
    """Only the release-bound custodian can accept the single output.

    Require a private, durable, insert-once slot for this audience and grant
    before disclosure. An interrupted transfer may confirm the identical
    bytes in that slot, never replace them or open the reserve again.
    """
    from scripts import ordinary_qualification_custody_v2 as archive

    sessions.require(custody is q._CUSTODY is archive.VERIFIER)
    slot = c.digest(c.encode([ROOT, scope, grant, audience]))
    confirmed = custody.require_result_slot(root=ROOT, receipt=scope, grant_id=grant,
                                            audience_sha256=audience, events=events, plan=packet.plan)
    sessions.require(custody is q._CUSTODY and type(confirmed) is str and confirmed == slot)
    return slot


def _durable_transaction(cur):
    # No settings changes. Reject a non-durable store or an enclosing transaction
    # that could roll the opening fence back together with the result.
    cur.execute("""SELECT pg_current_xact_id()::text,
                          current_setting('fsync') = 'on'
                          AND current_setting('synchronous_commit') IN ('on','remote_apply')
                          AND count(*) = 3 AND bool_and(relpersistence = 'p' AND relkind = 'r')
                   FROM pg_catalog.pg_class
                   WHERE oid IN ('nico_review_heads'::regclass, 'nico_review_decisions'::regclass,
                                 'nico_review_outputs'::regclass)""")
    xid, durable = cur.fetchone()
    sessions.require(durable is True and type(xid) is str and xid.isdecimal())
    return xid


def _opening_commitment(chain, grant, audience, slot, events):
    # Only attempt one exists. A transport retry is never another attempt.
    return c.digest(c.encode(["nico.opening.v1", ROOT, PLAN, chain, grant[0],
                              c.digest(events.release_receipt), 1, audience, slot]))


def _fresh(cur, custody):
    """Recheck the host's original standing and monotonic bound, never renew it."""
    from scripts import ordinary_reviewer_sessions_v1 as review

    tx = review._INSTANCE._local.transaction
    sessions.require(tx.cursor is cur and tx.host is review._INSTANCE)
    tx.finish()
    sessions.require(custody is q._CUSTODY)


def _vacant_slot(cur, custody, scope, grant, audience, packet, events):
    if not all(callable(getattr(custody, name, None))
               for name in ("guard_opening", "open_once", "source_identity")):
        raise _EvidenceProblem("missing protected single-use opening guard")
    _fresh(cur, custody)
    slot = _result_archive(custody, scope, grant, audience, packet, events)
    _fresh(cur, custody)
    sessions.require(custody.read_result(slot=slot) is None)
    cur.execute("SELECT 1 FROM nico_review_outputs WHERE receipt=%s", (scope,))
    sessions.require(cur.fetchone() is None)
    return slot


def _qualify_once(cur, custody, opening, packet, events, permit):
    # The frozen evaluator replays the source before calling open_once. The
    # release adapter must invoke this guard synchronously at that boundary,
    # after any waits and before disclosure. Never install a request adapter.
    release = c.digest(events.release_receipt)
    active = checked = False

    def before_open(release_sha256):
        nonlocal checked
        sessions.require(active and not checked and type(release_sha256) is str and release_sha256 == release)
        _fresh(cur, custody)
        checked = True

    _fresh(cur, custody)
    with custody.guard_opening(claim_sha256=opening, release_sha256=release,
                               before_open=before_open, permit=permit):
        active = True
        try:
            body = q.qualify(packet.inputs, packet.plan, PLAN, events)
        finally:
            active = False
    sessions.require(checked and custody is q._CUSTODY and type(body) is bytes and body)
    return body


def transition(store, pair, packet, *, phase, events=None):
    """Advance exactly one event. Only the explicit first release may open custody."""
    index = STEPS.index(phase)
    chain = _chain(index, events)
    purpose, scope = c.POLICY + "." + phase, chain[-1]
    with _access(store, pair, purpose, scope) as (cur, grant):
        position = _position(cur, chain)
        custody = q._CUSTODY
        _review_inputs(packet, index, position, events)
        c.require(chain == _chain(index, events), "custody record changed")
        if index == 4:
            from scripts import ordinary_qualification_custody_v2 as archive

            sessions.require(custody is q._CUSTODY is archive.VERIFIER)
            custody.require_archived_acceptance(events=events, scope=scope)
        if position != index:
            return Transition(phase, scope, NEXT[position])
        if index != 3:
            _advance(cur, chain, grant, None)
            return Transition(phase, scope, NEXT[index + 1])

        audience = sessions.outbox._audience("custodian", pair[0].binding)
        slot = _vacant_slot(cur, custody, scope, grant[0], audience, packet, events)
        opening = _opening_commitment(chain, grant, audience, slot, events)
        first = _durable_transaction(cur)
        permit = custody.claim_once(slot=slot, claim_sha256=opening)
        cur.execute("""UPDATE nico_review_heads SET head=%s, position_index=%s
                       WHERE root=%s AND head=%s AND position_index=3 AND clock_timestamp()<%s""",
                    (opening, _SPENT, ROOT, chain[2], grant[1]))
        sessions.require(cur.rowcount == 1)

    # Only the original call can cross this commit boundary. An ambiguous
    # acknowledgment never permits an opening. Custody still enforces global
    # single use of the source commitment, including across releases.
    with _access(store, pair, purpose, scope) as (cur, current):
        sessions.require(_durable_transaction(cur) != first and current == grant
                         and custody is q._CUSTODY and chain == _chain(index, events))
        position = _position(cur, chain, opening=opening)
        _review_inputs(packet, index, position, events)
        sessions.require(audience == sessions.outbox._audience("custodian", pair[0].binding)
                         and slot == _vacant_slot(cur, custody, scope, current[0], audience, packet, events)
                         and opening == _opening_commitment(chain, current, audience, slot, events)
                         and sessions.exact(cur, pair, purpose, scope) == current)
        body = _qualify_once(cur, custody, opening, packet, events, permit)
        _advance(cur, chain, current, (audience, body), opening=opening)
        # Commit the immutable original, delivery queue and head together.
        # Loss of the commit acknowledgement can never cause regeneration.
        custody.retain_result_once(slot=slot, original=body)
    return Transition(phase, scope, NEXT[index + 1])


def take_result(store, pair, packet, events):
    """Consume the sole delivery only after a fresh read of the committed original."""
    purpose, scope = grant_scope(STEPS[3], events)
    with _access(store, pair, purpose, scope) as (cur, authorization):
        grant, _ = authorization
        c.require(_position(cur, _chain(3, events)) == 4, "no result awaiting acceptance")
        custody = q._CUSTODY
        _authenticate(packet, _verify(packet), events, 3)
        audience = sessions.outbox._audience("custodian", pair[0].binding)
        _durable_transaction(cur)
        _fresh(cur, custody)
        slot = _result_archive(custody, scope, grant, audience, packet, events)
        retained = custody.read_result(slot=slot)
        sessions.require(type(retained) is bytes and retained)
        _fresh(cur, custody)
        # Fence the exact committed bytes outside this database's restore
        # domain. An ambiguous consumption must not enable another delivery.
        custody.fence_transfer(slot=slot, retained=retained)
        _fresh(cur, custody)
        body = sessions.outbox.take(cur, root=ROOT, receipt=scope, role="custodian",
                                    principal=pair[0].binding, grant_id=grant)
        sessions.require(custody is q._CUSTODY and retained == body)
    return body


def require_accepted(cur, qualification_sha256):
    """Use inside the same locked transaction as the one-run start grant."""
    from scripts import ordinary_qualification_custody_v2 as protected

    archive = q._RETAINED
    c.require(q._CUSTODY is protected.VERIFIER and type(archive) is q.Retained
              and archive.plan_sha256 == PLAN
              and c.identifier(qualification_sha256)
              and q.current_qualification() == qualification_sha256, "qualification unavailable")
    chain = _chain(4, archive.events)
    # Reconcile the authenticated retained original with the consumed digest.
    # The start role must never need SELECT on the private archive tables.
    cur.execute("""SELECT payload_sha256, consumed_at IS NOT NULL, payload IS NULL
                   FROM nico_review_outputs WHERE receipt=%s""", (chain[3],))
    c.require(cur.fetchall() == [(c.digest(archive.result), True, True)]
              and _position(cur, chain) == len(STEPS) and archive is q._RETAINED
              and q._CUSTODY is protected.VERIFIER
              and q.current_qualification() == qualification_sha256, "qualification not accepted")
    protected.VERIFIER.require_current_acceptance(cursor=cur, receipt=chain[-1],
                                                  result=archive.result_sha256, qualification=qualification_sha256)
    sessions.require(archive is q._RETAINED and q.current_qualification() == qualification_sha256)
    return chain[-1]
