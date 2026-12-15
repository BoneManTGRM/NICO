"""Optional NICO-only acquisition inside the existing detached specialist stage.

A specialist POST authorizes operation only. It can never grant review, requester
standing, a CLI mailbox, approval or issuance. Nothing here fetches or stores code.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import os
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nico.exact_source_python_measurement_v1 import RunBinding

_TARGET = "NICO_ORDINARY_SPECIALIST_CAPTURE_TARGET"
_CURRENT = ContextVar("nico_specialist_source_continuation", default=None)


@dataclass(frozen=True, slots=True, repr=False)
class _Continuation:
    store: object
    run_id: str
    role: str
    target: str
    expires: int
    deadline: float

    def __reduce_ex__(self, protocol):
        raise TypeError("private_continuation_not_serializable")

    def live(self):
        return (time.time() < self.expires and time.monotonic() < self.deadline
                and os.getenv(_TARGET) == self.target
                and os.getenv("NICO_ORDINARY_VERIFIED_COVERAGE_ENABLED") == "1"
                and os.getenv("NICO_ORDINARY_VERIFIED_COVERAGE_LOCAL_OVERFLOW_ENABLED") == "1")


@dataclass(frozen=True, slots=True, repr=False)
class SpecialistCaptureLease:
    binding: RunBinding
    snapshot_id: str
    ticket_id: str
    revision: int
    integrity: str
    continuation: _Continuation
    request_sha256: str

    def __reduce_ex__(self, protocol):
        raise TypeError("specialist_capture_lease_not_serializable")


def specialist_continuation(request, run_id):
    """Only middleware-verified specialist operation on the exact continuation.

    The server pin narrows an existing permission. No credential crosses the
    request boundary. The advisory lock and witnessed claim are checked later.
    """
    target = os.getenv(_TARGET, "")
    if not target or not target.startswith(run_id + ":"):
        return None
    from nico.comprehensive_run_store import ComprehensiveRunStore
    from nico.ordinary_continuity_witness_v1 import _specialist
    from nico.self_serve_candidate.run_identity import is_canonical_run_id
    from nico.source_function_witness_v1 import STORE_STATE_KEY
    from nico.specialist_access_v1 import SESSION_HEADER, validate_specialist_session

    role = _specialist(request)
    if (not role or not is_canonical_run_id(run_id) or request.method != "POST"
            or request.scope["path"] != f"/assessment/comprehensive-run/{run_id}/continue"):
        return None
    state = request.app.state
    store = state.comprehensive_api_controller._service._store
    runtime = state.comprehensive_runtime
    signed = validate_specialist_session(request.headers.get(SESSION_HEADER))
    now = time.time()
    if (signed is None or signed != request.state.nico_specialist_authority
            or signed["v"] != 2 or type(signed.get("iat")) is not int or type(signed.get("exp")) is not int
            or not signed["iat"] <= now < signed["exp"]
            or type(store) is not ComprehensiveRunStore or store._dialect != "postgres"
            or getattr(state, STORE_STATE_KEY, None) is not store
            or runtime.get("configured") is not True or runtime.get("persistence_adapter") != "postgres"
            or runtime.get("survives_container_replacement_verified") is not True
            or getattr(state, "requester_pilot_scope", None) is not None):
        return None
    mark = _Continuation(store, run_id, role, target, signed["exp"], time.monotonic() + signed["exp"] - now)
    return mark if mark.live() else None


@contextmanager
def scoped_specialist(mark, run_id, store):
    from nico.comprehensive_browser_continuation_dispatch_v1 import _POSTGRES_LOCK_RUN

    allowed = (type(mark) is _Continuation and mark.store is store and mark.live()
               and mark.run_id == run_id == _POSTGRES_LOCK_RUN.get())
    token = _CURRENT.set(mark if allowed else None)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def _witness(store, claim, binding, role):
    from nico.comprehensive_run_store import _decode_json_object_payload
    from nico.ordinary_continuity_review_v1 import specialist_start_facts
    from nico.ordinary_requester_capture_lease_v1 import _matches, _REQUEST_DIGEST

    with store._connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT i.payload, i.accepted_commit_sha, i.attempt_count, i.request_sha256
              FROM nico_comprehensive_runs r
              JOIN nico_comprehensive_intake_reservations i ON i.run_id=r.run_id
             WHERE r.run_id=%s AND r.repository=%s AND r.customer_id=%s AND r.project_id=%s
               AND r.commit_sha=%s AND r.evidence_ledger_id=%s AND r.revision=%s AND r.integrity_sha256=%s
               AND NOT r.terminal AND r.status='running' AND i.status='accepted'
               AND NOT EXISTS (SELECT 1 FROM nico_self_serve_report_grants g WHERE g.run_id=r.run_id)
        """, (binding.run_id, binding.repository, binding.customer_id, binding.project_id, binding.commit_sha,
              binding.evidence_ledger_id, claim["revision"], claim["integrity_sha256"]))
        row = cur.fetchone()
    if row is None or not _matches(_REQUEST_DIGEST, row[3]):
        return None
    payload = _decode_json_object_payload(row[0])
    if "requester_binding" in payload:
        return None
    facts = specialist_start_facts(binding, row[3], claim, (payload, *row[1:]))
    if (any(facts[k]["status"] != "verified" for k in ("reservation", "creation"))
            or any(facts[k]["status"] not in ("verified", "not_applicable")
                   for k in ("before_start_recovery", "after_start_reconciliation"))
            or any(facts[k].get("role") != role for k in ("reservation", "creation", "after_start_reconciliation"))):
        return None
    return row[3]


def resolve_specialist_lease(store, before, claim, ticket):
    """Join the live scoped operation to a witnessed start and winning stage CAS."""
    mark = _CURRENT.get()
    if type(mark) is not _Continuation or store is not mark.store or not mark.live():
        return None
    from nico.comprehensive_browser_continuation_dispatch_v1 import _POSTGRES_LOCK_RUN, _REQUESTER_AUTHORITY
    from nico.exact_source_python_measurement_v1 import NICO, RunBinding, _oid
    from nico.ordinary_requester_capture_lease_v1 import (
        _DIGEST, _PREVIOUS, _TICKET, _anonymous, _exact_snapshot, _matches, _owns_claim, _positive,
    )
    from nico.repository_snapshot import repository_snapshot_id

    try:
        identity = before["identity"]
        run = identity["run_id"]
        repo, commit = identity["repository"], identity["commit_sha"]
        stage = before["stage_results"][_PREVIOUS[-1]]
        snapshot = stage["snapshot"]
        tree = snapshot["tree_sha"]
        binding = RunBinding(repo, run, commit, tree, "ledger_comprehensive_" + run.removeprefix("comprun_"),
                             identity["customer_id"], identity["project_id"])
        snapshot_id = repository_snapshot_id(run, repo)
        if (_POSTGRES_LOCK_RUN.get() != run or _REQUESTER_AUTHORITY.get() is not None
                or run != mark.run_id or not repo.isascii() or repo.lower() != NICO
                or not _oid(commit) or not _oid(tree) or mark.target != f"{run}:{commit}:{tree}"
                or not _matches(_TICKET, ticket) or not _anonymous(before)
                or before.get("service_id") != "comprehensive" or before.get("terminal") is not False
                or before.get("status") not in ("running", "ready") or identity != claim["identity"]
                or tuple(before["completed_stages"]) != _PREVIOUS or stage["status"] != "complete"
                or stage["stage_id"] != _PREVIOUS[-1] or stage != claim["stage_results"][_PREVIOUS[-1]]
                or any(stage[k] != getattr(binding, k) for k in ("run_id", "repository", "commit_sha", "evidence_ledger_id"))
                or not _positive(before["revision"]) or not _positive(claim["revision"])
                or claim["revision"] != before["revision"] + 1
                or not all(_matches(_DIGEST, r["integrity_sha256"]) for r in (before, claim))
                or before["integrity_sha256"] == claim["integrity_sha256"]
                or not _exact_snapshot(snapshot, binding, snapshot_id)
                or not _owns_claim(claim, ticket_id=ticket, binding=binding)):
            return None
        digest = _witness(store, claim, binding, mark.role)
        if digest is not None and mark.live():
            return SpecialistCaptureLease(binding, snapshot_id, ticket, claim["revision"],
                                          claim["integrity_sha256"], mark, digest)
    except Exception:
        # A missing/malformed witness or unavailable store cannot mint a lease.
        return None
    return None


def still_authorized(lease, store, record):
    from nico.ordinary_requester_capture_lease_v1 import _owns_claim

    try:
        mark = lease.continuation
        from nico.ordinary_requester_capture_lease_v1 import STAGE

        execution = record["stage_results"][STAGE]["stage_execution"]
        return (type(lease) is SpecialistCaptureLease and mark.store is store and mark.live()
                and 0 <= time.time() - execution["started_epoch"] < execution["orphan_after_seconds"]
                and record["revision"] == lease.revision and record["integrity_sha256"] == lease.integrity
                and _owns_claim(record, ticket_id=lease.ticket_id, binding=lease.binding)
                and _witness(store, record, lease.binding, mark.role) == lease.request_sha256 and mark.live())
    except Exception:
        return False
