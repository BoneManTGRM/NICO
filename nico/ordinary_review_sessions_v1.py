"""Private Ordinary custody on the existing Comprehensive PostgreSQL store.

No DDL at application startup. A single fixed standing mount represents one
named pair. Serialize its mutations and protected commits across processes,
including when a session or grant does not exist yet. Never persist a bearer,
login challenge, password, signing key or provider token.
"""
from contextlib import contextmanager
from datetime import UTC, datetime

from nico import ordinary_review_outbox_v1 as outbox


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS nico_review_roles (
        slot TEXT PRIMARY KEY CHECK (slot IN ('owner','reviewer')),
        binding TEXT NOT NULL UNIQUE,
        withdrawn BOOLEAN NOT NULL DEFAULT FALSE
    )""",
    """CREATE TABLE IF NOT EXISTS nico_review_sessions (
        session_id TEXT PRIMARY KEY,
        slot TEXT NOT NULL REFERENCES nico_review_roles(slot),
        binding TEXT NOT NULL,
        operator_hash BYTEA NOT NULL UNIQUE,
        expires_at TIMESTAMPTZ NOT NULL,
        operator_until TIMESTAMPTZ NOT NULL CHECK (operator_until >= expires_at),
        revoked BOOLEAN NOT NULL DEFAULT FALSE
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS nico_review_current
       ON nico_review_sessions (slot) WHERE NOT revoked""",
    """CREATE TABLE IF NOT EXISTS nico_review_grants (
        grant_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL, reviewer_id TEXT NOT NULL,
        purpose TEXT NOT NULL, scope_sha256 TEXT NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked BOOLEAN NOT NULL DEFAULT FALSE,
        CHECK (owner_id <> reviewer_id),
        UNIQUE (owner_id, reviewer_id, purpose, scope_sha256)
    )""",
    """CREATE TABLE IF NOT EXISTS nico_review_worksheets (
        grant_id TEXT PRIMARY KEY REFERENCES nico_review_grants(grant_id),
        decision_sha256 TEXT NOT NULL,
        recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
    )""",
)


def require(ok, reason="private_review_authority_unavailable"):
    if not ok:
        raise PermissionError(reason)


def _lock_authority(cur, *, nonblocking):
    if nonblocking:
        cur.execute("SELECT pg_try_advisory_xact_lock(1648338191, 1936876918)")
        require(cur.fetchone()[0] is True, "private_review_retention_busy")
    else:
        cur.execute("SELECT pg_advisory_xact_lock(1648338191, 1936876918)")


@contextmanager
def locked(store, *, maintenance=False, report_cursor=None, read_only=False):
    """All writes, including cancellation, use this same transaction order."""
    require(store._dialect == "postgres")
    if report_cursor is not None:
        # The issuer already holds the run. Never wait behind a custodian
        # that might need that run. The issuer alone commits or rolls back,
        # so both advisory and row locks survive this context's exit.
        require(not read_only and maintenance and report_cursor.connection.autocommit is False)
        _lock_authority(report_cursor, nonblocking=True)
        yield report_cursor
        return
    with store._connection() as conn:
        require(conn.autocommit is False)
        cur = conn.cursor()
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ ONLY" if read_only
                    else "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        _lock_authority(cur, nonblocking=maintenance)
        yield cur
        conn.commit()


def prepare_schema(store):
    """Explicit release operation, never called by a login or application boot."""
    with locked(store) as cur:
        for statement in (*_SCHEMA, *outbox.SCHEMA):
            cur.execute(statement)


def enroll_roles(cur, bindings):
    # Reopening the process must never revive a withdrawn membership.
    for slot, binding in bindings.items():
        cur.execute("""INSERT INTO nico_review_roles(slot,binding) VALUES (%s,%s)
                       ON CONFLICT (slot) DO NOTHING""", (slot, binding))
        role(cur, slot, binding)


def role(cur, slot, binding):
    cur.execute("SELECT binding,withdrawn FROM nico_review_roles WHERE slot=%s FOR UPDATE", (slot,))
    require(cur.fetchone() == (binding, False), "private_review_role_absent_or_withdrawn")


def _cancel(cur, slot, session_id=None):
    cur.execute("""UPDATE nico_review_sessions SET revoked=TRUE
                   WHERE slot=%s AND NOT revoked AND (%s::text IS NULL OR session_id=%s)
                   RETURNING session_id""", (slot, session_id, session_id))
    row = cur.fetchone()
    if row is not None:
        cur.execute("""UPDATE nico_review_grants SET revoked=TRUE
                       WHERE owner_id=%s OR reviewer_id=%s""", (row[0], row[0]))
    return row is not None


def end(cur, slot, session_id=None, *, withdraw=False):
    if withdraw:
        cur.execute("UPDATE nico_review_roles SET withdrawn=TRUE WHERE slot=%s", (slot,))
        require(cur.rowcount == 1)
    changed = _cancel(cur, slot, session_id)
    outbox.discard(cur)
    return changed


def prune(cur):
    # Retain spent operator hashes through their original expiry. This also
    # rejects two same-role, same-second v2 tokens with identical bytes.
    cur.execute("""UPDATE nico_review_grants SET revoked=TRUE
                   WHERE NOT revoked AND (expires_at <= clock_timestamp() OR EXISTS (
                       SELECT 1 FROM nico_review_sessions s
                       WHERE s.session_id IN (owner_id,reviewer_id)
                         AND (s.revoked OR s.expires_at <= clock_timestamp())))""")
    outbox.discard(cur)
    cur.execute("UPDATE nico_review_sessions SET revoked=TRUE WHERE NOT revoked AND expires_at <= clock_timestamp()")
    cur.execute("DELETE FROM nico_review_sessions WHERE operator_until <= clock_timestamp()")


def replace(cur, login):
    role(cur, login.slot, login.binding)
    prune(cur)
    _cancel(cur, login.slot)
    outbox.discard(cur)
    cur.execute("""INSERT INTO nico_review_sessions(session_id,slot,binding,operator_hash,expires_at,operator_until)
                   SELECT %s,%s,%s,%s,%s,%s WHERE clock_timestamp() < %s
                   ON CONFLICT DO NOTHING""",
                (login.session_id, login.slot, login.binding, login.digest, login.expiry,
                 login.operator_until, login.expiry))
    require(cur.rowcount == 1, "private_review_session_expired_or_reused")


def active(cur, login):
    cur.execute("""SELECT 1 FROM nico_review_sessions WHERE slot=%s AND binding=%s
                   AND session_id=%s AND operator_hash=%s AND expires_at=%s AND NOT revoked
                   AND expires_at > clock_timestamp() FOR UPDATE""",
                (login.slot, login.binding, login.session_id, login.digest, login.expiry))
    return cur.fetchone() is not None


def session(cur, login):
    role(cur, login.slot, login.binding)
    require(active(cur, login), "private_review_session_inactive")


def authorize(cur, pair, grant):
    for login in pair:
        session(cur, login)
    cur.execute("""INSERT INTO nico_review_grants
                   (grant_id,owner_id,reviewer_id,purpose,scope_sha256,expires_at)
                   SELECT %s,%s,%s,%s,%s,%s WHERE clock_timestamp() < %s
                   ON CONFLICT DO NOTHING""",
                (grant.grant_id, pair[0].session_id, pair[1].session_id, grant.purpose,
                 grant.scope, grant.expiry, grant.expiry))
    require(cur.rowcount == 1, "private_review_grant_expired_or_reused")


def revoke(cur, grant_id):
    cur.execute("UPDATE nico_review_grants SET revoked=TRUE WHERE grant_id=%s", (grant_id,))
    require(cur.rowcount == 1, "private_review_grant_unknown")
    outbox.discard(cur)


def commit_worksheet(cur, grant_id, decisions_sha256):
    """One blind decision commitment per signed grant. Never scoring approval."""
    cur.execute("""INSERT INTO nico_review_worksheets(grant_id,decision_sha256)
                   SELECT grant_id,%s FROM nico_review_grants
                   WHERE grant_id=%s AND NOT revoked AND expires_at > clock_timestamp()
                   ON CONFLICT DO NOTHING""", (decisions_sha256, grant_id))
    require(cur.rowcount == 1, "private_review_worksheet_denied")


def exact(cur, pair, purpose, scope):
    for login in pair:
        session(cur, login)
    cur.execute("""SELECT grant_id,expires_at FROM nico_review_grants
                   WHERE owner_id=%s AND reviewer_id=%s AND purpose=%s AND scope_sha256=%s
                   AND NOT revoked AND expires_at > clock_timestamp() FOR UPDATE""",
                (pair[0].session_id, pair[1].session_id, purpose, scope))
    row = cur.fetchone()
    require(row is not None, "private_review_exact_grant_missing")
    expiry = row[1].astimezone(UTC)
    require(datetime.now(UTC) < expiry <= min(x.expiry for x in pair), "private_review_grant_expired")
    return row[0], expiry
