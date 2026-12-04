"""Inactive durable implementation of the short-lived OAuth state store.

The caller supplies a fresh non-autocommit connection to trusted storage.
No credentials, session cookies, routes or migration execution live here.
"""
from contextlib import closing, contextmanager
import json
import re
from math import isfinite

from .oauth_state import Pending, TOKEN
from .pending_intake import decode_pending, encode_pending

_TABLE = "nico_self_serve_oauth_pending"
_SCHEMA = f"""CREATE TABLE {_TABLE} (
    state_hash {{binary_type}} NOT NULL PRIMARY KEY,
    browser_hash {{binary_type}} NOT NULL,
    redirect_uri TEXT NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    verifier TEXT NOT NULL,
    intake_json TEXT
)"""
SQLITE_SCHEMA = _SCHEMA.format(binary_type="BLOB")
POSTGRES_SCHEMA = _SCHEMA.format(binary_type="BYTEA")


def _digest(value):
    return type(value) is bytes and len(value) == 32


def _timestamp(value):
    return type(value) in (int, float) and 0 <= value < 2**53 and isfinite(value)


class SqlOAuthStateStore:
    """Consume commits before returning; a subsequent failed exchange cannot reopen state."""

    def __init__(self, connect, *, dialect):
        if dialect not in ("sqlite", "postgres"):
            raise ValueError("unknown OAuth state storage dialect")
        self._connect = connect
        self._p = "?" if dialect == "sqlite" else "%s"

    @contextmanager
    def _transaction(self):
        with closing(self._connect()) as conn:
            if getattr(conn, "autocommit", False) is True or getattr(conn, "isolation_level", "transactional") is None and self._p == "?":
                raise ValueError("OAuth state requires non-autocommit connection")
            try:
                with closing(conn.cursor()) as cursor:
                    yield cursor
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def insert_unique(self, state_hash, pending):
        if (
            not _digest(state_hash) or type(pending) is not Pending
            or not _digest(pending.browser_hash) or not _timestamp(pending.expires_at)
            or type(pending.redirect_uri) is not str or not pending.redirect_uri
            or type(pending.verifier) is not str or not TOKEN.fullmatch(pending.verifier)
        ):
            raise ValueError("invalid pending OAuth state")
        intake_json = encode_pending(pending.intake)
        if pending.return_key is not None:
            if not re.fullmatch(r"[a-f0-9]{64}", pending.return_key):
                raise ValueError("invalid completion binding")
            intake_json = json.dumps({"direct_v1": pending.return_key, "draft": intake_json})
        holders = ", ".join((self._p,) * 6)
        with self._transaction() as cursor:
            cursor.execute(
                f"INSERT INTO {_TABLE} (state_hash, browser_hash, redirect_uri, expires_at, verifier, intake_json) "
                f"VALUES ({holders})", (state_hash, pending.browser_hash, pending.redirect_uri,
                                        pending.expires_at, pending.verifier, intake_json),
            )

    def consume_matching(self, state_hash, browser_hash, redirect_uri, now):
        if (not _digest(state_hash) or not _digest(browser_hash) or
                type(redirect_uri) is not str or not redirect_uri or not _timestamp(now)):
            return None
        p = self._p
        with self._transaction() as cursor:
            cursor.execute(
                f"DELETE FROM {_TABLE} WHERE state_hash = {p} AND browser_hash = {p} "
                f"AND redirect_uri = {p} AND expires_at > {p} RETURNING expires_at, verifier, intake_json",
                (state_hash, browser_hash, redirect_uri, now),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            expires_at, verifier, intake_json = row
            if (not _timestamp(expires_at) or type(verifier) is not str or
                    TOKEN.fullmatch(verifier) is None):
                return None
            try:
                return_key = None
                envelope = json.loads(intake_json) if intake_json else None
                if isinstance(envelope, dict) and "direct_v1" in envelope:
                    return_key = envelope["direct_v1"]
                    if set(envelope) != {"direct_v1", "draft"} or not isinstance(return_key, str) or not re.fullmatch(r"[a-f0-9]{64}", return_key):
                        return None
                    intake_json = envelope["draft"]
                intake = decode_pending(intake_json)
            except ValueError:
                return None
            return Pending(browser_hash, redirect_uri, expires_at, verifier, intake, return_key)

    def prune_expired(self, now):
        """Called by the app's retention job once this draft is mounted."""
        if not _timestamp(now):
            raise ValueError("invalid trusted time")
        with self._transaction() as cursor:
            cursor.execute(f"DELETE FROM {_TABLE} WHERE expires_at <= {self._p}", (now,))
            return cursor.rowcount
