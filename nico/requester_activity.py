"""Attempt liveness only. Never grant authority or replace run/lease checks."""
from contextlib import asynccontextmanager, closing, contextmanager
from contextvars import ContextVar
from uuid import uuid4

from nico import requester_lifecycle as lifecycle

_current = ContextVar("requester_activity", default=None)


# Structural contract for scripts/requester_activity.sql. This cannot identify
# the intended production primary. Evaluate inside the statement using the table.
ACTIVITY_TABLE_OK = """
EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = 1
    JOIN pg_catalog.pg_index i ON i.indrelid = c.oid AND i.indisprimary
    WHERE c.oid = 'nico_requester_activity'::regclass
      AND n.nspname = current_schema() AND c.relkind = 'r' AND c.relpersistence = 'p'
      AND NOT (c.relrowsecurity OR c.relispartition OR c.relhassubclass)
      AND NOT c.relhastriggers AND NOT c.relhasrules
      AND c.relnatts = 1 AND NOT a.attisdropped AND a.attname = 'attempt'
      AND a.atttypid = 'pg_catalog.uuid'::regtype AND a.attnotnull AND NOT a.atthasdef
      AND i.indisvalid AND i.indimmediate AND i.indnatts = 1 AND i.indkey[0] = a.attnum
      AND NOT pg_is_in_recovery()
)
"""


class _Attempt:
    # Never reuse a run, task or lease key. A restart cannot retire its predecessor.
    def __init__(self, connect):
        self.connect = connect
        self.key = uuid4()
        self.unresolved = False
        self.origin = lifecycle.accepting()
        if lifecycle.requested() and self.origin is None:
            raise RuntimeError("requester_generation_unavailable")
        self._write(f"""
            INSERT INTO nico_requester_activity (attempt)
            SELECT %s WHERE {ACTIVITY_TABLE_OK}
              AND has_table_privilege('nico_requester_activity', 'DELETE')
              AND has_column_privilege('nico_requester_activity', 'attempt', 'SELECT')
        """)

        parent = _current.get()
        if self.origin and not lifecycle.activity_event(
                self.origin, self.key, "attempt_registered", parent.key if parent else None):
            # Preserve the committed activity key on any evidence gap.
            raise RuntimeError("requester_activity_unconfirmed")

    def _write(self, statement):
        try:
            with closing(self.connect()) as conn, conn.cursor() as cur:
                if conn.autocommit:
                    raise RuntimeError
                cur.execute("SET LOCAL synchronous_commit = on")
                cur.execute(statement, (self.key,))
                if cur.rowcount != 1:
                    raise RuntimeError
                conn.commit()
        except Exception:
            raise RuntimeError("requester_activity_unconfirmed") from None

    def finish(self):
        if self.origin and self.origin != lifecycle.accepting():
            self.unresolved = True
        if not self.unresolved:
            self._write(f"DELETE FROM nico_requester_activity WHERE attempt = %s AND {ACTIVITY_TABLE_OK}")
            lifecycle.activity_event(self.origin, self.key, "activity_row_retired")


def attempt_origin():
    attempt = _current.get()
    if attempt is not None and attempt.origin == lifecycle.current():
        return attempt.origin
    return None


def require_current_attempt():
    attempt = _current.get()
    if lifecycle.requested() or (attempt is not None and attempt.origin):
        if attempt is None or not attempt.origin or attempt.origin != lifecycle.accepting():
            retain_attempt()
            raise RuntimeError("requester_generation_unavailable")
    return attempt


def record_request_evidence(run_id, request_digest, commit, *, locale=None, content=None):
    """Retain the existing verified intent and edition identity, never a bearer or report."""
    attempt = require_current_attempt()
    if attempt is None or attempt.origin is None:
        return
    if (not lifecycle.request_event(attempt.origin, attempt.key, run_id, request_digest,
                                    commit, locale, content)
            or attempt.origin != lifecycle.accepting()):
        retain_attempt()
        raise PermissionError("requester_evidence_unconfirmed")


def attempt_fenced():
    """Only gate existing requester work. Never fence unrelated specialist jobs."""
    attempt = _current.get()
    if attempt is not None and (attempt.origin or lifecycle.requested()):
        if not attempt.origin or attempt.origin != lifecycle.accepting():
            retain_attempt()
            return True
    return False


def attempt_digest():
    attempt = _current.get()
    return lifecycle.fingerprint(attempt.key) if attempt is not None else None


def retain_attempt():
    current = _current.get()
    if current is not None:
        current.unresolved = True
        return str(current.key)


@asynccontextmanager
async def activity(app):
    from starlette.concurrency import run_in_threadpool
    from nico.self_serve_candidate.runtime_mount import _configured_factory

    try:
        attempt = await run_in_threadpool(_Attempt, _configured_factory(app))
    except BaseException:
        # An in-process issuer request can fail underneath a continuing sweep.
        retain_attempt()
        raise
    token = _current.set(attempt)
    try:
        yield
    finally:
        _current.reset(token)
    # Cancellation/abnormal exit may leave a pool call alive. No cleanup on unwind.
    await run_in_threadpool(attempt.finish)


def guarded_target(target, *, stopped=None):
    """Register before Thread.start, while the parent is still outstanding."""
    parent = _current.get()
    if parent is None:
        return target
    try:
        require_current_attempt()
        child = _Attempt(parent.connect)
    except BaseException:
        # The caller may convert the failed handoff to a terminal run status.
        retain_attempt()
        raise

    def invoke(*args, **kwargs):
        token = _current.set(child)
        try:
            # Supervisors must still be able to stop a child after a veto.
            result = target(*args, **kwargs)
        finally:
            _current.reset(token)
        # Only this target can retire itself. Neither join(timeout), owner loss,
        # watchdog, retry nor a different process can attest to its return.
        if stopped is None or stopped():
            child.finish()
        return result

    return invoke


@contextmanager
def scanner_retry(store, scan):
    """An operator resume has no browser context. Resolve the durable binding."""
    from nico.self_serve_candidate.run_identity import is_requester_run_id
    from nico.storage import PostgresAdapter

    run_id = scan.get("run_id")
    if not is_requester_run_id(run_id) or _current.get() is not None:
        yield
        return
    adapter = getattr(store, "adapter", store)
    if not isinstance(adapter, PostgresAdapter):
        raise RuntimeError("requester_retry_scope_unconfirmed")
    with closing(adapter._connect()) as conn, conn.cursor() as cur:
        # A legacy direct run can share the prefix without a public intake.
        # Require its canonical identity before classifying a missing reservation.
        cur.execute("""
            SELECT CASE
                WHEN i.payload ? 'requester_binding' THEN true
                -- Ordinary intake sets both namespaces. A missing binding
                -- for a possible requester is ambiguous, never a legacy opt-out.
                WHEN starts_with(r.customer_id, 'github-user-')
                 AND starts_with(r.project_id, 'github-repository-') THEN NULL
                WHEN i.run_id IS NULL THEN false
                WHEN jsonb_typeof(i.payload) = 'object' THEN false
            END AS private
            FROM nico_comprehensive_runs r
            LEFT JOIN nico_comprehensive_intake_reservations i USING (run_id)
            WHERE r.run_id = %s AND r.commit_sha = %s AND r.repository = %s
              AND r.customer_id = %s AND r.project_id = %s
              AND NOT pg_is_in_recovery()
              AND NOT row_security_active('nico_comprehensive_runs')
              AND NOT row_security_active('nico_comprehensive_intake_reservations')
        """, (run_id, scan.get("snapshot_commit_sha"), scan.get("repository"),
              scan.get("customer_id"), scan.get("project_id")))
        rows = cur.fetchall()
    if len(rows) != 1 or type(rows[0]["private"]) is not bool:
        raise RuntimeError("requester_retry_scope_unconfirmed")
    if not rows[0]["private"]:
        yield
        return
    attempt = _Attempt(adapter._connect)
    token = _current.set(attempt)
    try:
        yield
    finally:
        _current.reset(token)
    attempt.finish()
