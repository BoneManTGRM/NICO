"""Dormant store for one read of a sign-in prefill, not an authorization record."""
from contextlib import closing, contextmanager
from hashlib import sha256
from math import isfinite
import json

from .oauth_state import TOKEN
from .pending_intake import PendingIntake, decode_pending, encode_pending

PREFILL_TTL_SECONDS = 120
_SCHEMA = """CREATE TABLE nico_self_serve_requester_prefill (
    session_hash {binary} NOT NULL PRIMARY KEY,
    actor_id BIGINT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    intake_json TEXT NOT NULL
)"""
SQLITE_SCHEMA = _SCHEMA.format(binary="BLOB")
POSTGRES_SCHEMA = _SCHEMA.format(binary="BYTEA")

_MARK_SESSION = """INSERT INTO nico_self_serve_requester_prefill
    (session_hash, actor_id, expires_at, intake_json) VALUES (?, ?, ?, 'null')"""
_CHECK_SESSION = """SELECT 1 FROM nico_self_serve_requester_prefill
    WHERE session_hash = ? AND actor_id = ? AND expires_at > ? AND intake_json = 'null'"""
_WRITE_ENTRY = """INSERT INTO nico_self_serve_requester_prefill
    (session_hash, actor_id, expires_at, intake_json) VALUES (?, ?, ?, ?)"""
_READ_ENTRY = """SELECT actor_id, intake_json FROM nico_self_serve_requester_prefill
    WHERE session_hash = ? AND expires_at > ?"""
_ACCEPT_ENTRY = """UPDATE nico_self_serve_requester_prefill SET intake_json = ?
    WHERE session_hash = ? AND actor_id = ? AND expires_at > ?"""
_TRANSFER_ENTRY = """UPDATE nico_self_serve_requester_prefill SET session_hash = ?
    WHERE session_hash = ? AND actor_id = ? AND expires_at > ?"""
_REVOKE_SESSION = """DELETE FROM nico_self_serve_requester_prefill
    WHERE session_hash IN (?, ?)"""
_PREFILL_ACTOR = """SELECT actor_id FROM nico_self_serve_requester_prefill
    WHERE session_hash = ? AND expires_at > ?"""
_CONSUME_PREFILL = """DELETE FROM nico_self_serve_requester_prefill
    WHERE session_hash = ? AND actor_id = ? AND expires_at > ? RETURNING intake_json"""
_PRUNE_EXPIRED = "DELETE FROM nico_self_serve_requester_prefill WHERE expires_at <= ?"


def _entry_key(key):
    return sha256(b"nico requester continuation\0" + key).digest()


def _session_hash(session):
    if type(session) is not str or TOKEN.fullmatch(session) is None:
        return None
    return sha256(b"nico requester prefill\0" + session.encode("ascii")).digest()


def _identity(actor_id, session):
    # The actor must come from verified sign-in or the verified receipt lookup.
    if type(actor_id) is not int or not 0 < actor_id < 2**63:
        return None
    return _session_hash(session)


class SqlRequesterPrefill:
    """Bind the prefill to a verified actor and a fresh app-owned browser session."""

    def __init__(self, connect, *, dialect, clock):
        if dialect not in ("sqlite", "postgres"):
            raise ValueError("unsupported prefill storage")
        self._connect, self._clock = connect, clock
        self._p = "?" if dialect == "sqlite" else "%s"

    def _now(self):
        value = self._clock()
        if type(value) not in (int, float) or not isfinite(value) or not 0 <= value < 2**52:
            raise ValueError("invalid trusted time")
        return value

    @contextmanager
    def _transaction(self):
        with closing(self._connect()) as conn:
            if (getattr(conn, "autocommit", False) is True
                    or self._p == "?" and conn.isolation_level is None):
                raise ValueError("prefill storage requires transactions")
            try:
                with closing(conn.cursor()) as cursor:
                    yield cursor
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def stage(self, *, actor_id: int, trusted_session: str, intake: PendingIntake) -> None:
        session_hash = _identity(actor_id, trusted_session)
        if session_hash is None or type(intake) is not PendingIntake:
            raise ValueError("invalid verified prefill")
        fields = (session_hash, actor_id, self._now() + PREFILL_TTL_SECONDS, encode_pending(intake))
        with self._transaction() as cursor:
            cursor.execute(_WRITE_ENTRY.replace("?", self._p), fields)

    def resolve_prefill_actor(self, *, receipt: str) -> int | None:
        """Resolve a prefill-only browser receipt, never a general app session."""
        session_hash = _session_hash(receipt)
        if session_hash is None:
            return None
        with self._transaction() as cursor:
            cursor.execute(_PREFILL_ACTOR.replace("?", self._p), (session_hash, self._now()))
            row = cursor.fetchone()
        return row[0] if row is not None else None

    def consume(self, *, actor_id: int, trusted_session: str) -> PendingIntake | None:
        session_hash = _identity(actor_id, trusted_session)
        if session_hash is None:
            return None
        with self._transaction() as cursor:
            cursor.execute(_CONSUME_PREFILL.replace("?", self._p), (session_hash, actor_id, self._now()))
            row = cursor.fetchone()
            if row is None:
                return None
            try:
                return decode_pending(row[0])
            except ValueError:
                return None

    # A separate hash domain for each row keeps form receipts, session
    # revocation, and continuity selectors independent.
    def mark_session(self, *, key: bytes, actor_id: int, record: dict):
        deadline = self._now() + PREFILL_TTL_SECONDS
        with self._transaction() as cursor:
            cursor.execute(_MARK_SESSION.replace("?", self._p), (key, actor_id, deadline))
            cursor.execute(_WRITE_ENTRY.replace("?", self._p),
                           (_entry_key(key), actor_id, deadline, json.dumps(record)))

    def read_session(self, key: bytes):
        if key is None:
            return None
        with self._transaction() as cursor:
            cursor.execute(_READ_ENTRY.replace("?", self._p), (_entry_key(key), self._now()))
            row = cursor.fetchone()
            if row is None:
                return None
            actor, payload = row
            cursor.execute(_CHECK_SESSION.replace("?", self._p), (key, actor, self._now()))
            return (actor, json.loads(payload)) if cursor.fetchone() else None

    def transfer_to_oauth(self, key, replacement, actor):
        """Invalidate the old browser session and preserve only its pinned intent for one callback."""
        with self._transaction() as cursor:
            now = self._now()
            for source, target in ((key, replacement), (_entry_key(key), _entry_key(replacement))):
                cursor.execute(_TRANSFER_ENTRY.replace("?", self._p), (target, source, actor, now))
                if cursor.rowcount != 1:
                    raise PermissionError

    def record_accepted(self, key, actor, record):
        with self._transaction() as cursor:
            cursor.execute(_ACCEPT_ENTRY.replace("?", self._p),
                           (json.dumps(dict(record, accepted=True)), _entry_key(key), actor, self._now()))
            if cursor.rowcount != 1:
                raise PermissionError

    def session_is_active(self, *, key: bytes, actor_id: int):
        with self._transaction() as cursor:
            cursor.execute(_CHECK_SESSION.replace("?", self._p), (key, actor_id, self._now()))
            return cursor.fetchone() is not None

    def revoke_session(self, key: bytes):
        with self._transaction() as cursor:
            cursor.execute(_REVOKE_SESSION.replace("?", self._p), (key, _entry_key(key)))

    def prune_expired(self) -> int:
        with self._transaction() as cursor:
            cursor.execute(_PRUNE_EXPIRED.replace("?", self._p), (self._now(),))
            return cursor.rowcount
