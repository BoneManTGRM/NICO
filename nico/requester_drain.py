"""Read-only durable indicators. A database snapshot cannot certify fleet drain."""
from contextlib import closing
from datetime import datetime, timezone
from time import monotonic

from nico import requester_lifecycle as lifecycle
from nico.requester_activity import ACTIVITY_TABLE_OK
from nico.storage import STORE, PostgresAdapter

# Only the binding marks a requester reservation. Never select payloads into
# Python or fetch editions. Categories may overlap and must not be summed.
_COUNTS = (
    "acquiring", "expired_acquiring", "reacquiring", "retryable_intake_failures",
    "nonterminal_runs", "ready_runs", "running_runs",
    "background_running", "background_restarts_running",
    "scans_queued_or_running", "render_leases", "issuance_candidates",
    "prepared_current", "unmatched_accepted", "scans_recovery_required",
    "outstanding_attempts",
)
_QUERY = f"""
WITH intake AS (
    SELECT run_id, status, accepted_commit_sha, failure_retryable,
           lease_until_epoch, attempt_count
    FROM nico_comprehensive_intake_reservations
    WHERE payload ? 'requester_binding'
), runs AS (
    SELECT i.run_id, i.status AS intake_status, i.accepted_commit_sha,
           r.commit_sha, r.revision, r.status, r.terminal
    FROM intake i LEFT JOIN nico_comprehensive_runs r USING (run_id)
), issuing AS (
    SELECT g.state FROM runs r
    LEFT JOIN nico_self_serve_report_grants g USING (run_id, revision)
    WHERE r.intake_status = 'accepted' AND r.commit_sha = r.accepted_commit_sha
      AND r.terminal AND r.status = 'review_required'
), stages AS (
    SELECT j.payload->>'restart_count' AS restarts
    FROM client_jobs j JOIN intake i ON i.run_id = (j.payload->>'run_id')
    WHERE j.payload->>'workflow' = 'comprehensive_background_stage'
      AND j.status = 'running'
)
SELECT statement_timestamp(), pg_is_in_recovery(),
    (SELECT count(*) FROM intake WHERE status = 'acquiring'),
    (SELECT count(*) FROM intake WHERE status = 'acquiring'
        AND lease_until_epoch <= extract(epoch FROM statement_timestamp())),
    (SELECT count(*) FROM intake WHERE status = 'acquiring' AND attempt_count > 1),
    (SELECT count(*) FROM intake WHERE status = 'failed' AND failure_retryable),
    (SELECT count(*) FROM runs WHERE NOT terminal),
    (SELECT count(*) FROM runs WHERE NOT terminal AND status = 'ready'),
    (SELECT count(*) FROM runs WHERE NOT terminal AND status = 'running'),
    (SELECT count(*) FROM stages),
    (SELECT count(*) FROM stages WHERE restarts ~ '^[1-9][0-9]*$'),
    (SELECT count(*) FROM scanner_runs s JOIN intake i ON i.run_id = (s.payload->>'run_id')
        WHERE s.status IN ('queued', 'running')),
    (SELECT count(*) FROM nico_comprehensive_final_report_jobs j JOIN intake USING (run_id)
        WHERE j.status IN ('queued', 'rendering', 'running')),
    (SELECT count(*) FROM issuing WHERE state IS NULL),
    (SELECT count(*) FROM issuing WHERE state = 'prepared'),
    (SELECT count(*) FROM runs WHERE intake_status = 'accepted'
        AND commit_sha IS DISTINCT FROM accepted_commit_sha),
    (SELECT count(*) FROM scanner_runs s JOIN intake i ON i.run_id = (s.payload->>'run_id')
        WHERE s.status = 'recovery_required'),
    (SELECT count(*) FROM nico_requester_activity){{identity}}
WHERE {ACTIVITY_TABLE_OK} AND NOT EXISTS (
    SELECT 1 FROM unnest(ARRAY[
        'nico_comprehensive_intake_reservations', 'nico_comprehensive_runs',
        'nico_self_serve_report_grants', 'nico_comprehensive_final_report_jobs',
        'client_jobs', 'scanner_runs', 'nico_requester_activity'
    ]) AS sources(name) WHERE row_security_active(name::regclass)
)
"""


_SQL = _QUERY.format(identity="")
_BOUND_SQL = _QUERY.format(identity=(
    ", current_database(), current_schema(), session_user, current_user, pg_postmaster_start_time()"
))


def requester_drain(app):
    # Attempt registration does not fence legacy replicas or prove both hosts
    # closed. Even an all-zero projection must remain unknown.
    unknown = {"drain": "unknown", "observed_at": None, "counts": None}
    started = monotonic()
    try:
        from nico.self_serve_candidate.runtime_mount import _configured_factory

        # The shared scanner/job store is initialized from DATABASE_URL.
        # Do not combine counts from differently configured storage sources.
        if (app.state.comprehensive_runtime.get("database_url_source") != "DATABASE_URL"
                or getattr(app.state, "requester_pilot_scope", None) is not None
                or not isinstance(STORE.adapter, PostgresAdapter)):
            return unknown
        origin = lifecycle.current()
        if lifecycle.requested() and (not origin or not origin["database_binding_sha256"]
                                      or origin["entry_veto"] is not True
                                      or origin["requester_routes_registered"] is not False
                                      or origin["prefill_enabled"] is not False):
            return unknown
        connect = _configured_factory(app)
        with closing(connect()) as conn, conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '3s'")
            # Project backend identity in the same statement and snapshot.
            cur.execute(_BOUND_SQL if origin else _SQL)
            observed, standby, *counts = cur.fetchone()
            identity = counts[len(_COUNTS):]
            counts = counts[:len(_COUNTS)]
            conn.rollback()
        if (standby is not False or observed.tzinfo is None
                or not 0 <= (datetime.now(timezone.utc) - observed).total_seconds() <= 5
                or len(identity) != (5 if origin else 0)
                or (elapsed := monotonic() - started) > 5
                or not all(type(n) is int and n >= 0 for n in counts)):
            return unknown
        result = {"drain": "unknown", "observed_at": observed.astimezone(timezone.utc).isoformat(),
                  "counts": dict(zip(_COUNTS, counts, strict=True))}
        if origin:
            binding = lifecycle.drain_binding(origin, observed, result["counts"], int(elapsed * 1000), *identity)
            if binding is None:
                return unknown
            result["local_observation"] = binding
        return result
    except Exception:
        return unknown
