"""Private study decisions and single-use outputs on the host's PostgreSQL cursor.

The caller owns the transaction, live session and role checks. Propagate every
failure to rollback and disclose a taken output only after successful commit.
"""
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
import json
import re

from nico.ordinary_architecture_decision import Delivery


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS nico_review_heads (
        root TEXT PRIMARY KEY, head TEXT NOT NULL, position_index INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS nico_review_decisions (
        receipt TEXT PRIMARY KEY, root TEXT NOT NULL REFERENCES nico_review_heads(root),
        previous TEXT NOT NULL, phase TEXT NOT NULL, claim BOOLEAN NOT NULL,
        recorded_at TIMESTAMPTZ NOT NULL, grant_id TEXT NOT NULL UNIQUE,
        expires_at TIMESTAMPTZ NOT NULL,
        UNIQUE (root, previous), UNIQUE (root, phase, claim)
    )""",
    """CREATE TABLE IF NOT EXISTS nico_review_outputs (
        receipt TEXT NOT NULL REFERENCES nico_review_decisions(receipt),
        audience_sha256 TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
        payload BYTEA, consumed_at TIMESTAMPTZ,
        PRIMARY KEY (receipt, audience_sha256),
        CHECK (consumed_at IS NULL OR payload IS NULL)
    )""",
)

# The two prediction claims and their results are distinct irreversible events.
_LABELERS = ("calibration_first", "calibration_second", "holdout_first", "holdout_second")
_FLOW = (
    ("freeze", False, _LABELERS),
    ("labels", False, ("adjudicator",)),
    ("adjudicate", False, ("adjudicator",)),
    ("calibration", True, ("custodian",)),
    ("calibration", False, ("adjudicator",)),
    ("seal", False, ("custodian",)),
    ("holdout", True, ("custodian",)),
    ("holdout", False, ("adjudicator",)),
    ("measurements", False, ("approver",)),
    ("approval", False, ("custodian",)),
)


def _require(valid):
    if not valid:
        raise PermissionError("private_review_output_unavailable")


def _keys(*keys):
    _require(all(type(key) is str and re.fullmatch("[0-9a-f]{64}", key) for key in keys))


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _audience(role, principal):
    _require(all(type(value) is str and value.strip() for value in (role, principal)))
    return sha256(_encode([role, principal])).hexdigest()


def _live_grant(cur, grant_id):
    # Serialize with withdrawal. A transaction's CURRENT_TIMESTAMP can predate
    # a wait on the grant or another reader of the same output.
    cur.execute("""SELECT expires_at FROM nico_review_grants
                   WHERE grant_id=%s AND revoked IS FALSE AND expires_at > clock_timestamp()
                   FOR SHARE""", (grant_id,))
    row = cur.fetchone()
    _require(row is not None)
    return row[0]


def stage(cur, *, root, previous, event, deliveries, grant_id, expires_at) -> str:
    """Advance one exact study head and stage all of its recipient commitments."""
    _keys(root, previous, grant_id)
    _require(type(expires_at) is datetime and expires_at.tzinfo is UTC
             and type(event) is bytes and type(deliveries) is tuple)
    document = json.loads(event)
    _require(type(document) is dict and event == _encode(document)
             and document.keys() == {"version", "previous", "phase", "claim", "inputs", "outputs", "recorded_at"}
             and document["version"] == "nico.private-architecture-study.v1"
             and document["previous"] == previous and type(document["inputs"]) is dict
             and type(document["claim"]) is bool)
    recorded = datetime.fromisoformat(document["recorded_at"])
    _require(recorded.tzinfo is UTC and recorded < expires_at)
    outputs = []
    for item in deliveries:
        _require(type(item) is Delivery and type(item.body) is bytes and item.body)
        _audience(item.role, item.principal)
        outputs.append([item.role, item.principal, sha256(item.body).hexdigest()])
    _require(document["outputs"] == outputs and len({d.principal for d in deliveries}) == len(deliveries))
    transition = (document["phase"], document["claim"], tuple(d.role for d in deliveries))
    # A complete failed measurement consumes the same grant and previous
    # head as success. Commit only the event digest. No approver delivery
    # and no successor, even after a process restart or outbox cleanup.
    failed = transition == ("measurements", False, ())
    if failed:
        _require({"holdout_result", "support"} <= document["inputs"].keys()
                 and any(name.startswith("check_") for name in document["inputs"]))
        index = _FLOW.index(("measurements", False, ("approver",)))
    else:
        _require(transition in _FLOW)
        index = _FLOW.index(transition)
    receipt = sha256(event).hexdigest()
    _require((previous == root) == (index == 0) and receipt not in (root, previous))
    _require(expires_at <= _live_grant(cur, grant_id))

    if index == 0:
        cur.execute("""INSERT INTO nico_review_heads (root, head, position_index)
                       VALUES (%s,%s,0) ON CONFLICT (root) DO NOTHING""", (root, root))
    cur.execute("""UPDATE nico_review_heads SET head=%s, position_index=%s
                   WHERE root=%s AND head=%s AND position_index=%s""",
                (receipt, -1 if failed else index + 1, root, previous, index))
    _require(cur.rowcount == 1)
    cur.execute("""INSERT INTO nico_review_decisions
                   (receipt, root, previous, phase, claim, recorded_at, grant_id, expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (receipt, root, previous, document["phase"], document["claim"], recorded, grant_id, expires_at))
    _require(cur.rowcount == 1)
    # Keep no copy of the event, input attestations or participant names.
    for item, (_, _, digest) in zip(deliveries, outputs, strict=True):
        cur.execute("""INSERT INTO nico_review_outputs
                       (receipt, audience_sha256, payload_sha256, payload)
                       VALUES (%s,%s,%s,%s)""",
                    (receipt, _audience(item.role, item.principal), digest, item.body))
        _require(cur.rowcount == 1)
    cur.execute("SELECT clock_timestamp() < %s", (expires_at,))
    _require(cur.fetchone()[0] is True)
    return receipt


def take(cur, *, root, receipt, role, principal, grant_id) -> bytes:
    """Consume only the authenticated recipient's output from this grant."""
    _keys(root, receipt, grant_id)
    audience = _audience(role, principal)
    deadline = _live_grant(cur, grant_id)
    cur.execute("""SELECT o.payload, o.payload_sha256, d.expires_at
                   FROM nico_review_outputs o JOIN nico_review_decisions d USING (receipt)
                   WHERE d.root=%s AND d.receipt=%s AND d.grant_id=%s AND o.audience_sha256=%s
                     AND o.payload IS NOT NULL AND o.consumed_at IS NULL
                     AND d.expires_at > clock_timestamp()
                   FOR UPDATE OF o""", (root, receipt, grant_id, audience))
    row = cur.fetchone()
    _require(row is not None and row[2] <= deadline)
    payload, digest, expires_at = row
    if type(payload) is memoryview:
        payload = payload.tobytes()
    _keys(digest)
    _require(type(payload) is bytes and payload and compare_digest(sha256(payload).hexdigest(), digest))
    cur.execute("""UPDATE nico_review_outputs SET payload=NULL, consumed_at=clock_timestamp()
                   WHERE receipt=%s AND audience_sha256=%s AND payload_sha256=%s
                     AND consumed_at IS NULL AND payload IS NOT NULL AND clock_timestamp() < %s""",
                (receipt, audience, digest, expires_at))
    _require(cur.rowcount == 1)
    return payload


def discard(cur) -> None:
    """Erase inaccessible queued bytes, retaining decision and claim history."""
    cur.execute("""UPDATE nico_review_outputs o SET payload=NULL
                   FROM nico_review_decisions d LEFT JOIN nico_review_grants g ON g.grant_id=d.grant_id
                   WHERE o.receipt=d.receipt AND o.payload IS NOT NULL
                     AND (d.expires_at <= clock_timestamp() OR g.revoked IS NOT FALSE
                          OR g.expires_at <= clock_timestamp())""")
