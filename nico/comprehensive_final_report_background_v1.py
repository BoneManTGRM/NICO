from __future__ import annotations

import os
import threading
import time
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any, Mapping

from nico.comprehensive_blocked_run_recovery_v1 import (
    rewind_blocked_run_for_final_artifact_recovery,
)
from nico.comprehensive_final_report_execution_boundary_v4 import (
    FINAL_REPORT_STAGE_ID,
    execute_final_report_stage,
)
from nico.comprehensive_run_record import SUCCESS_STAGE_STATUSES, apply_comprehensive_stage_result
from nico.comprehensive_run_store import ComprehensiveRunConflict, ComprehensiveRunStore

VERSION = "nico.comprehensive_final_report_background.v6"
DEFAULT_HEARTBEAT_SECONDS = 5.0
DEFAULT_ORPHAN_SECONDS = 30.0
DEFAULT_MAX_PUBLICATION_SECONDS = 900.0
DEFAULT_MAX_QUEUE_SECONDS = 7200.0
_RUNNING_REASON = "final_report_background_publication_in_progress"
_ACTIVE_JOB_STATUSES = {"queued", "rendering", "running"}
_TERMINAL_JOB_STATUSES = {
    "complete",
    "blocked",
    "failed",
    "cancelled",
    "superseded",
    "expired",
}
_LOCAL_TASKS: dict[str, dict[str, Any]] = {}
_LOCAL_TASKS_LOCK = threading.RLock()
_PUBLICATION_SLOT = threading.BoundedSemaphore(value=1)


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _bounded_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _heartbeat_seconds() -> float:
    return _bounded_float(
        "NICO_COMPREHENSIVE_FINAL_REPORT_HEARTBEAT_SECONDS",
        DEFAULT_HEARTBEAT_SECONDS,
        1.0,
        30.0,
    )


def _orphan_seconds() -> float:
    return _bounded_float(
        "NICO_COMPREHENSIVE_FINAL_REPORT_ORPHAN_SECONDS",
        DEFAULT_ORPHAN_SECONDS,
        10.0,
        300.0,
    )


def _max_publication_seconds() -> float:
    return _bounded_float(
        "NICO_COMPREHENSIVE_FINAL_REPORT_MAX_PUBLICATION_SECONDS",
        DEFAULT_MAX_PUBLICATION_SECONDS,
        120.0,
        7200.0,
    )


def _max_queue_seconds() -> float:
    return _bounded_float(
        "NICO_COMPREHENSIVE_FINAL_REPORT_MAX_QUEUE_SECONDS",
        DEFAULT_MAX_QUEUE_SECONDS,
        120.0,
        14400.0,
    )


def _marker(record: Mapping[str, Any]) -> Mapping[str, Any]:
    stage_results = record.get("stage_results")
    if not isinstance(stage_results, Mapping):
        return {}
    value = stage_results.get(FINAL_REPORT_STAGE_ID)
    if not isinstance(value, Mapping):
        return {}
    if _text(value.get("status")).casefold() != "running":
        return {}
    if _text(value.get("reason")) != _RUNNING_REASON:
        return {}
    return value


def _marker_lease(record: Mapping[str, Any]) -> str:
    value = _marker(record)
    execution = value.get("stage_execution")
    if not isinstance(execution, Mapping):
        return ""
    return _text(execution.get("lease_id"))


def _context_has_committed_ordinary_coverage(context: Mapping[str, Any]) -> bool:
    # This is only an opt-in marker, never proof. The renderer verifies the
    # protected CAS result separately before entering any coverage authority.
    stages = context.get("prior_stage_results")
    stage = stages.get("repository_and_delivery_evidence") if isinstance(stages, Mapping) else None
    return isinstance(stage, Mapping) and "ordinary_verified_coverage_commit_v1" in stage


def _committed_coverage_scope(store, *, lease_id, context):
    """Enter private coverage scope from the exact protected final CAS record."""
    if not _context_has_committed_ordinary_coverage(context):
        return nullcontext()
    from nico.exact_source_python_measurement_v1 import RunBinding
    from nico.generated_coverage_render_scope_v1 import generated_coverage_authority
    from nico.ordinary_committed_coverage_readback_v1 import committed_ordinary_coverage

    record = store.load(_text(context.get("run_id")))
    identity = record["identity"]
    snapshot = record["stage_results"]["immutable_repository_snapshot"]["snapshot"]
    fields = ("repository", "run_id", "commit_sha", "evidence_ledger_id", "customer_id", "project_id")
    if (_marker_lease(record) != lease_id or record.get("terminal") is not False
            or any(context.get(key) != identity.get(key) for key in fields)):
        raise ValueError("ordinary_coverage_final_report_claim_mismatch")
    binding = RunBinding(
        identity["repository"], identity["run_id"], identity["commit_sha"], snapshot["tree_sha"],
        identity["evidence_ledger_id"], identity["customer_id"], identity["project_id"],
    )
    projection = committed_ordinary_coverage(record, trusted_scope=binding)
    if projection is None:
        raise ValueError("ordinary_coverage_final_report_proof_missing")
    return generated_coverage_authority(
        projection, publication_claim=(lease_id, record["revision"], record["integrity_sha256"]),
    )


_FINAL_COVERAGE_EXECUTION_KEY = "ordinary_verified_final_coverage_v1"


def _bind_final_coverage_result(result, *, current, lease_id, authority):
    """Bind an internal typed render range to the same final-stage CAS."""
    output = dict(result)
    prior = output.get("stage_execution")
    execution = dict(prior) if isinstance(prior, Mapping) else {}
    # Never accept the reserved receipt from any executor output.
    if _FINAL_COVERAGE_EXECUTION_KEY in execution:
        execution.pop(_FINAL_COVERAGE_EXECUTION_KEY)
        output["stage_execution"] = execution
    status = _text(output.get("status") or "complete").casefold()
    if status not in SUCCESS_STAGE_STATUSES:
        return output
    if authority is None:
        stages = current.get("stage_results") or {}
        source = stages.get("repository_and_delivery_evidence") or {}
        canonical = (output.get("report_package") or {}).get("json") or {}
        if ("ordinary_verified_coverage_commit_v1" in source
                or "verified_source_coverage_presentation_v1" in canonical):
            raise ValueError("ordinary_final_coverage_composer_authority_required")
        return output
    from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRange
    from nico.ordinary_coverage_stage_commit_v1 import STAGE, STAGE_COMMIT_KEY
    from nico.source_table_export_binding import _encoded
    from nico.verified_complexity_view_v1 import _digest

    package = output["report_package"]
    locale = current["identity"]["report_language"]
    current_receipt = current["stage_results"][STAGE][STAGE_COMMIT_KEY]
    covered = authority.finalized_source_ranges.get(locale)
    original = authority.composed_ranges.get(locale)
    projection = authority.projection.payload()
    if (authority.publication_claim != (lease_id, current["revision"], current["integrity_sha256"])
            or status != "complete" or execution.get("publication_lease_id") != lease_id
            or execution.get("publication_phase") != "published"
            or package["json"].get("report_language") != locale
            or type(covered) is not CoveragePageRange or type(original) is not CoveragePageRange
            or covered.locale != locale or original.locale != locale
            or covered.page_count != 1 or original.page_count != 1 or covered.first_page < 2
            or covered.artifact_sha256 != package.get("pdf_sha256")
            or covered.projection_sha256 != original.projection_sha256
            or current_receipt.get("projection_sha256") != _digest(projection)
            or _encoded(package["json"].get("verified_source_coverage_presentation_v1")) != _encoded(projection)):
        raise ValueError("ordinary_final_coverage_composer_authority_mismatch")
    execution[_FINAL_COVERAGE_EXECUTION_KEY] = {
        "schema": _FINAL_COVERAGE_EXECUTION_KEY,
        "source_run_id": current["identity"]["run_id"],
        "source_commit_sha": current["identity"]["commit_sha"],
        "committed_final_revision": int(current["revision"]) + 1,
        "measurement_projection_sha256": current_receipt["projection_sha256"],
        "publication_lease_id": lease_id,
        "locale": locale,
        "first_page": covered.first_page,
        "page_count": covered.page_count,
        "projection_page_sha256": covered.projection_sha256,
        "source_pdf_sha256": covered.artifact_sha256,
        "canonical_truth_sha256": package["canonical_truth_sha256"],
    }
    output["stage_execution"] = execution
    return output


def _local_task_active(lease_id: str) -> bool:
    """Return whether this process still owns a live publication task."""

    normalized = _text(lease_id)
    if not normalized:
        return False
    with _LOCAL_TASKS_LOCK:
        state = _LOCAL_TASKS.get(normalized)
        if not isinstance(state, Mapping):
            return False
        stop = state.get("stop")
        if not isinstance(stop, threading.Event) or stop.is_set():
            return False
        invoke_thread = state.get("invoke_thread")
        if not isinstance(invoke_thread, threading.Thread):
            return True
        return invoke_thread.is_alive() or invoke_thread.ident is None


def _job_fresh(job: Mapping[str, Any] | None, *, now_epoch: float) -> bool:
    if not isinstance(job, Mapping):
        return False
    if _text(job.get("status")).casefold() not in _ACTIVE_JOB_STATUSES:
        return False
    try:
        heartbeat = float(job.get("heartbeat_epoch") or 0.0)
    except (TypeError, ValueError):
        return False
    return heartbeat > 0.0 and max(0.0, now_epoch - heartbeat) < _orphan_seconds()


def _job_deadline_state(
    job: Mapping[str, Any] | None,
    *,
    now_epoch: float,
) -> dict[str, Any]:
    if not isinstance(job, Mapping):
        return {
            "active": False,
            "overdue": False,
            "phase": "missing",
            "started_epoch": 0.0,
            "elapsed_seconds": 0.0,
            "deadline_seconds": 0.0,
        }

    status = _text(job.get("status")).casefold()
    if status not in _ACTIVE_JOB_STATUSES:
        return {
            "active": False,
            "overdue": False,
            "phase": status or "unknown",
            "started_epoch": 0.0,
            "elapsed_seconds": 0.0,
            "deadline_seconds": 0.0,
        }

    try:
        started_epoch = float(job.get("started_epoch") or 0.0)
    except (TypeError, ValueError):
        started_epoch = 0.0

    phase = "queued" if status == "queued" else "rendering"
    deadline_seconds = _max_queue_seconds() if phase == "queued" else _max_publication_seconds()
    elapsed_seconds = max(0.0, now_epoch - started_epoch) if started_epoch > 0.0 else 0.0
    return {
        "active": True,
        "overdue": started_epoch > 0.0 and elapsed_seconds >= deadline_seconds,
        "phase": phase,
        "lease_status": status,
        "started_epoch": started_epoch,
        "elapsed_seconds": elapsed_seconds,
        "deadline_seconds": deadline_seconds,
    }


def _running_result(
    context: Mapping[str, Any],
    *,
    lease_id: str,
    started_epoch: float,
) -> dict[str, Any]:
    return {
        "status": "running",
        "reason": _RUNNING_REASON,
        "summary": (
            "Final report generation is continuing behind the durable exact-run "
            "boundary without holding the browser continuation request open."
        ),
        "retryable": False,
        "cancelable": True,
        "artifacts_available": False,
        "run_id": _text(context.get("run_id")),
        "repository": _text(context.get("repository")),
        "commit_sha": _text(context.get("commit_sha")),
        "evidence_ledger_id": _text(context.get("evidence_ledger_id")),
        "human_review_required": True,
        "client_delivery_allowed": False,
        "stage_execution": {
            "artifact_schema": VERSION,
            "mode": "durable_final_report_publication",
            "lease_id": lease_id,
            "started_epoch": started_epoch,
            "publication_phase_at_claim": "queued",
            "heartbeat_interval_seconds": _heartbeat_seconds(),
            "orphan_after_seconds": _orphan_seconds(),
            "max_queue_seconds": _max_queue_seconds(),
            "max_publication_seconds": _max_publication_seconds(),
            "publication_deadline_scope": "renderer_execution_only",
            "deadline_enforcement_mode": "autonomous_watchdog_and_advance",
            "automatic_bounded_recovery": True,
            "expired_worker_capacity_reclaim": True,
            "late_result_fencing": "canonical_publication_lease",
            "detached_background_execution": True,
            "canonical_run_write_pending": True,
            "canonical_run_written_by_final_report_coordinator": True,
            "canonical_run_written_only_by_request_thread": False,
            "full_result_job_serialization": False,
            "exact_run_recovery_supported": True,
            "provider_lifetime_owner": "durable_final_report_coordinator",
            "nested_timeout_thread": False,
            "process_local_render_capacity": 1,
            "human_review_required": True,
            "client_delivery_allowed": False,
        },
    }


def _overdue_result(
    context: Mapping[str, Any],
    *,
    lease_id: str,
    deadline: Mapping[str, Any],
) -> dict[str, Any]:
    phase = _text(deadline.get("phase")) or "rendering"
    if phase == "queued":
        message = (
            "Final report publication could not acquire bounded renderer capacity before "
            "the durable queue deadline. The exact run can retry final-report publication "
            "without rerunning completed scanners."
        )
    else:
        message = (
            "Final report rendering exceeded the durable renderer-execution deadline. "
            "The exact run can retry final-report publication without rerunning completed scanners."
        )
    return {
        "status": "blocked",
        "reason": "final_report_publication_deadline_exceeded",
        "error_code": "final_report_publication_deadline_exceeded",
        "error_message": message,
        "technical_reason": (
            "final_report_publication_deadline_exceeded:"
            f"stage={FINAL_REPORT_STAGE_ID}:phase={phase}"
        ),
        "retryable": True,
        "cancelable": True,
        "artifacts_available": False,
        "recovery_supported": True,
        "recovery_scope": "final_report_only",
        "run_id": _text(context.get("run_id")),
        "repository": _text(context.get("repository")),
        "commit_sha": _text(context.get("commit_sha")),
        "evidence_ledger_id": _text(context.get("evidence_ledger_id")),
        "human_review_required": True,
        "client_delivery_allowed": False,
        "stage_execution": {
            "artifact_schema": VERSION,
            "mode": "durable_final_report_publication",
            "publication_lease_id": lease_id,
            "deadline_phase": phase,
            "started_epoch": float(deadline.get("started_epoch") or 0.0),
            "elapsed_seconds": float(deadline.get("elapsed_seconds") or 0.0),
            "deadline_seconds": float(deadline.get("deadline_seconds") or 0.0),
            "max_queue_seconds": _max_queue_seconds(),
            "max_publication_seconds": _max_publication_seconds(),
            "publication_deadline_scope": "renderer_execution_only",
            "deadline_enforced_by": "durable_final_report_coordinator_watchdog_or_advance",
            "deadline_enforcement_mode": "autonomous_watchdog_and_advance",
            "automatic_bounded_recovery": True,
            "expired_worker_capacity_reclaim": True,
            "late_result_fencing": "canonical_publication_lease",
            "provider_lifetime_owner": "durable_final_report_coordinator",
            "nested_timeout_thread": False,
            "detached_background_execution": True,
            "canonical_run_write_required": True,
            "recovery_supported": True,
            "recovery_scope": "final_report_only",
            "human_review_required": True,
            "client_delivery_allowed": False,
        },
    }


def _with_publication_metadata(
    result: Mapping[str, Any],
    *,
    lease_id: str,
    render_started_epoch: float,
) -> dict[str, Any]:
    output = dict(result)
    prior = output.get("stage_execution")
    execution = dict(prior) if isinstance(prior, Mapping) else {}
    execution.update(
        {
            "publication_coordinator_schema": VERSION,
            "publication_lease_id": lease_id,
            "publication_phase": "published",
            "render_started_epoch": render_started_epoch,
            "detached_background_execution": True,
            "canonical_run_write_required": True,
            "canonical_run_written_by_final_report_coordinator": True,
            "canonical_run_written_only_by_request_thread": False,
            "full_result_job_serialization": False,
            "provider_lifetime_owner": "durable_final_report_coordinator",
            "nested_timeout_thread": False,
            "process_local_render_capacity": 1,
            "max_queue_seconds": _max_queue_seconds(),
            "max_publication_seconds": _max_publication_seconds(),
            "publication_deadline_scope": "renderer_execution_only",
            "deadline_enforcement_mode": "autonomous_watchdog_and_advance",
            "automatic_bounded_recovery": True,
            "expired_worker_capacity_reclaim": True,
            "late_result_fencing": "canonical_publication_lease",
        }
    )
    output["stage_execution"] = execution
    output["human_review_required"] = True
    output["client_delivery_allowed"] = False
    return output


def _acquire_publication_slot(stop: threading.Event) -> bool:
    while not stop.is_set():
        if _PUBLICATION_SLOT.acquire(timeout=0.25):
            return True
    return False


def _release_local_task_capacity(state: dict[str, Any]) -> None:
    state_lock = state.get("state_lock")
    if state_lock is None:
        return
    should_release = False
    with state_lock:
        if bool(state.get("slot_acquired")) and not bool(state.get("slot_released")):
            state["slot_released"] = True
            should_release = True
    if should_release:
        _PUBLICATION_SLOT.release()


class FinalReportPublicationCoordinator:
    """Run final report generation outside the HTTP continuation lifetime.

    The canonical run receives one small running marker. A separate durable lease row
    receives only heartbeat metadata. The generated PDF/HTML/Markdown/JSON package is
    never serialized through the lease table. The durable worker owns provider
    lifetime directly and process-local rendering is serialized so concurrent runs do
    not starve status and readiness transport in the single production process.

    Queue wait and renderer execution are bounded independently. Waiting for the single
    renderer does not consume the renderer-execution deadline. Once capacity is acquired,
    the durable lease atomically transitions from ``queued`` to ``rendering`` and resets
    the deadline clock. The deadline is enforced both when continuation advances and by
    the worker's own watchdog, so status-only polling cannot leave the canonical run at
    the final-report stage forever. A renderer that exceeds its hard lease is fenced from
    late publication, its logical capacity is reclaimed, and the existing bounded exact-
    run final-artifact recovery generation is consumed automatically. A repeated failure
    after that single recovery attempt remains terminal and visible. Scoring, artifact
    validation, human review, and client-delivery gates remain unchanged.
    """

    def __init__(self, store: ComprehensiveRunStore) -> None:
        self._store = store

    def advance(
        self,
        record: dict[str, Any],
        executor,
        context: Mapping[str, Any],
    ) -> dict[str, Any]:
        run_id = _text(context.get("run_id"))
        if not run_id:
            raise ValueError("final_report_run_id_required")

        lease_id = _marker_lease(record)
        if lease_id:
            latest = self._store.load(run_id)
            if int(latest.get("revision") or 0) != int(record.get("revision") or 0):
                return latest
            if _marker_lease(latest) != lease_id:
                return latest
            record = latest

            job = self._store.load_final_report_job(lease_id)
            now_epoch = time.time()
            deadline = _job_deadline_state(job, now_epoch=now_epoch)
            if bool(deadline.get("overdue")):
                with _LOCAL_TASKS_LOCK:
                    state = _LOCAL_TASKS.get(lease_id)
                isolated_recovery = state.get("recover_deadline") if isinstance(state, dict) else None
                if callable(isolated_recovery):
                    return isolated_recovery(record, executor=executor, context=context)
                supervised = isinstance(state, dict) and "watchdog_stop" in state
                # Serialize request-driven expiry/recovery with the local
                # supervisor and renderer cleanup. Both callers retain one plan.
                with state["state_lock"] if supervised else nullcontext():
                    expired = self._expire_publication(
                        record, lease_id=lease_id, context=context,
                    )
                    return self._recover_after_deadline(
                        expired, executor=executor, context=context,
                        recovery_state=state["recovery_state"] if supervised else None,
                    )
            if _local_task_active(lease_id):
                return record
            if _job_fresh(job, now_epoch=now_epoch):
                return record
            latest = self._store.load(run_id)
            if int(latest.get("revision") or 0) != int(record.get("revision") or 0):
                return latest
            record = latest
            self._safe_job_update(lease_id, status="superseded")

        return self._claim_and_launch(record, executor, context)

    def _expire_publication(
        self,
        record: dict[str, Any],
        *,
        lease_id: str,
        context: Mapping[str, Any],
    ) -> dict[str, Any]:
        run_id = _text(context.get("run_id"))
        latest = self._store.load(run_id)
        if int(latest.get("revision") or 0) != int(record.get("revision") or 0):
            return latest
        if _marker_lease(latest) != lease_id:
            return latest

        job = self._store.load_final_report_job(lease_id)
        deadline = _job_deadline_state(job, now_epoch=time.time())
        if not bool(deadline.get("overdue")):
            return latest

        result = _overdue_result(
            context,
            lease_id=lease_id,
            deadline=deadline,
        )
        expected_revision = int(latest["revision"])
        updated = apply_comprehensive_stage_result(
            latest,
            stage_id=FINAL_REPORT_STAGE_ID,
            result=result,
        )
        try:
            persisted = self._store.save(updated, expected_revision=expected_revision)
        except ComprehensiveRunConflict:
            return self._store.load(run_id)
        # Renderer cancellation must not cancel supervision of the persisted
        # deadline's recovery. Keep this task registered until reconciliation.
        with _LOCAL_TASKS_LOCK:
            state = _LOCAL_TASKS.get(lease_id)
        if isinstance(state, dict) and "watchdog_stop" in state:
            with state["state_lock"]:
                state["recovery_record"] = persisted
        self._stop_local_task(lease_id)
        self._safe_job_update(lease_id, status="expired")
        return persisted

    def _recover_after_deadline(
        self,
        record: dict[str, Any],
        *,
        executor,
        context: Mapping[str, Any],
        recovery_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Consume the existing one-attempt recovery budget and relaunch immediately.

        The blocked failure is persisted first so a process crash never erases the hard
        deadline evidence. Recovery then uses the canonical final-artifact rewind helper,
        preserving the same exact run, immutable repository snapshot, completed scanner
        evidence, and bounded recovery history. A concurrent recovery winner is respected.
        """

        run_id = _text(context.get("run_id"))
        if record.get("terminal") is not True:
            return record
        recovery_state = recovery_state if recovery_state is not None else {}
        recovered = recovery_state.get("rewound")
        if recovered is None:
            try:
                recovered = rewind_blocked_run_for_final_artifact_recovery(record)
            except Exception:
                return record
            recovery_state["rewound"] = recovered
        if recovered == record:
            return record
        # A failed save may have committed the rewind. Reconcile the exact
        # planned record before retrying, never consume another recovery budget
        # or overwrite a concurrent claimant's marker/result.
        latest = self._store.load(run_id)
        if latest == recovered:
            persisted = latest
        elif latest == record:
            try:
                persisted = self._store.save(
                    recovered,
                    expected_revision=int(record["revision"]),
                )
            except ComprehensiveRunConflict:
                return self._store.load(run_id)
        else:
            claim = recovery_state.get("claim")
            if not isinstance(claim, dict) or latest != claim["record"]:
                if isinstance(claim, dict) and _marker_lease(latest) != claim["lease_id"]:
                    self._safe_job_update(claim["lease_id"], status="superseded")
                return latest
            persisted = recovered
        retry_context = dict(context)
        retry_context["recovery_history"] = list(persisted.get("recovery_history") or [])
        return self._claim_and_launch(
            persisted, executor, retry_context, claim_state=recovery_state,
        )

    def _claim_and_launch(
        self,
        record: dict[str, Any],
        executor,
        context: Mapping[str, Any],
        *,
        claim_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        run_id = _text(context.get("run_id"))
        claim = claim_state.get("claim") if claim_state is not None else None
        if claim is None:
            lease_id = f"frpub_{uuid.uuid4().hex}"
            started_epoch = time.time()
            marker = _running_result(context, lease_id=lease_id, started_epoch=started_epoch)
            claim = {
                "lease_id": lease_id, "started_epoch": started_epoch, "started_at": _now_iso(),
                "record": apply_comprehensive_stage_result(
                    record, stage_id=FINAL_REPORT_STAGE_ID, result=marker,
                ),
            }
            if claim_state is not None:
                claim_state["claim"] = claim
        lease_id = claim["lease_id"]
        started_epoch = claim["started_epoch"]
        updated = claim["record"]
        if claim_state is not None:
            latest = self._store.load(run_id)
            if latest == updated:
                # Save committed but its caller observed an error. This exact
                # pending claim has not launched yet; do not allocate a new lease.
                if not _local_task_active(lease_id):
                    self._start_worker(lease_id=lease_id, executor=executor, context=dict(context))
                return latest
            if latest != record:
                if _marker_lease(latest) != lease_id:
                    self._safe_job_update(lease_id, status="superseded")
                return latest
        if claim_state is None or self._store.load_final_report_job(lease_id) is None:
            self._store.create_final_report_job(
                lease_id=lease_id, run_id=run_id, started_epoch=started_epoch,
                heartbeat_epoch=started_epoch, updated_at=claim["started_at"], status="queued",
            )
        expected_revision = int(record["revision"])
        try:
            claimed = self._store.save(updated, expected_revision=expected_revision)
        except ComprehensiveRunConflict:
            self._safe_job_update(lease_id, status="superseded")
            return self._store.load(run_id)

        self._start_worker(
            lease_id=lease_id,
            executor=executor,
            context=dict(context),
        )
        return claimed

    def _start_worker(
        self,
        *,
        lease_id: str,
        executor,
        context: Mapping[str, Any],
    ) -> None:
        stop = threading.Event()
        watchdog_stop = threading.Event()
        state_lock = threading.RLock()
        state: dict[str, Any] = {
            "stop": stop,
            "watchdog_stop": watchdog_stop,
            "recovery_state": {},
            "phase": "queued",
            "state_lock": state_lock,
            "slot_acquired": False,
            "slot_released": False,
        }

        def release_slot_once() -> None:
            _release_local_task_capacity(state)

        def heartbeat() -> None:
            interval = _heartbeat_seconds()
            while not stop.wait(interval):
                with state_lock:
                    phase = _text(state.get("phase")) or "queued"
                    self._safe_job_update(lease_id, status=phase)

        def watchdog() -> None:
            interval = max(0.05, min(_heartbeat_seconds(), 5.0))
            run_id = _text(context.get("run_id"))
            try:
                while not watchdog_stop.wait(interval):
                    try:
                        expired = state.get("recovery_record")
                        if expired is None:
                            job = self._store.load_final_report_job(lease_id)
                            deadline = _job_deadline_state(job, now_epoch=time.time())
                            if not bool(deadline.get("overdue")):
                                continue
                            current = self._store.load(run_id)
                            with state_lock:
                                # advance() may have persisted recovery while this
                                # watchdog was loading the pre-expiry record.
                                expired = state.get("recovery_record")
                                if expired is None:
                                    expired = self._expire_publication(
                                        current, lease_id=lease_id, context=context,
                                    )
                                    if _marker_lease(expired) == lease_id:
                                        continue
                                    state["recovery_record"] = expired
                                    release_slot_once()
                        with state_lock:
                            self._recover_after_deadline(
                                expired, executor=executor, context=context,
                                recovery_state=state["recovery_state"],
                            )
                    except Exception:
                        # Retry canonical reconciliation on the existing interval
                        # even after the expired renderer has stopped/exited.
                        continue
                    stop.set()
                    return
            finally:
                watchdog_stop.set()
                with _LOCAL_TASKS_LOCK:
                    if _LOCAL_TASKS.get(lease_id) is state:
                        _LOCAL_TASKS.pop(lease_id, None)

        def invoke() -> None:
            outcome = "failed"
            slot_acquired = False
            render_started_epoch = 0.0
            try:
                slot_acquired = _acquire_publication_slot(stop)
                if not slot_acquired:
                    outcome = "cancelled"
                    return
                with state_lock:
                    state["slot_acquired"] = True

                render_started_epoch = time.time()
                with state_lock:
                    transitioned = self._transition_job_to_rendering(
                        lease_id,
                        render_started_epoch=render_started_epoch,
                    )
                    if transitioned:
                        state["phase"] = "rendering"
                if not transitioned:
                    outcome = "superseded"
                    return

                with _committed_coverage_scope(
                    self._store, lease_id=lease_id, context=context,
                ) as coverage_authority:
                    result = execute_final_report_stage(
                        executor,
                        context,
                        durable_coordinator_owns_lifetime=True,
                    )
                outcome = self._publish_result(
                    lease_id=lease_id,
                    run_id=_text(context.get("run_id")),
                    coverage_authority=coverage_authority,
                    result=_with_publication_metadata(
                        result,
                        lease_id=lease_id,
                        render_started_epoch=render_started_epoch,
                    ),
                )
            except BaseException:
                outcome = "failed"
            finally:
                if slot_acquired:
                    release_slot_once()
                stop.set()
                self._safe_job_update(lease_id, status=outcome)
                with state_lock:
                    if state.get("recovery_record") is None:
                        watchdog_stop.set()

        heartbeat_thread = threading.Thread(
            target=heartbeat,
            name=f"nico-final-report-heartbeat-{lease_id[-8:]}",
            daemon=True,
        )
        watchdog_thread = threading.Thread(
            target=watchdog,
            name=f"nico-final-report-watchdog-{lease_id[-8:]}",
            daemon=True,
        )
        invoke_thread = threading.Thread(
            target=invoke,
            name=f"nico-final-report-publication-{lease_id[-8:]}",
            daemon=True,
        )
        state.update(
            {
                "heartbeat_thread": heartbeat_thread,
                "watchdog_thread": watchdog_thread,
                "invoke_thread": invoke_thread,
            }
        )
        with _LOCAL_TASKS_LOCK:
            _LOCAL_TASKS[lease_id] = state

        try:
            heartbeat_thread.start()
            watchdog_thread.start()
            invoke_thread.start()
        except BaseException:
            stop.set()
            watchdog_stop.set()
            release_slot_once()
            self._safe_job_update(lease_id, status="failed")
            with _LOCAL_TASKS_LOCK:
                if _LOCAL_TASKS.get(lease_id) is state:
                    _LOCAL_TASKS.pop(lease_id, None)
            raise

    def _transition_job_to_rendering(
        self,
        lease_id: str,
        *,
        render_started_epoch: float,
    ) -> bool:
        try:
            return self._store.transition_final_report_job_to_rendering(
                lease_id,
                started_epoch=render_started_epoch,
                heartbeat_epoch=render_started_epoch,
                updated_at=_now_iso(),
            )
        except Exception:
            return False

    def _stop_local_task(self, lease_id: str) -> None:
        with _LOCAL_TASKS_LOCK:
            state = _LOCAL_TASKS.get(lease_id)
            if isinstance(state, dict) and state.get("recovery_record") is None:
                _LOCAL_TASKS.pop(lease_id, None)
        if not isinstance(state, dict):
            return
        stop = state.get("stop")
        if isinstance(stop, threading.Event):
            stop.set()
        _release_local_task_capacity(state)

    def _publish_result(
        self,
        *,
        lease_id: str,
        run_id: str,
        result: Mapping[str, Any],
        coverage_authority=None,
    ) -> str:
        for _ in range(4):
            current = self._store.load(run_id)
            if FINAL_REPORT_STAGE_ID in set(current.get("completed_stages") or []):
                return "complete"
            if _marker_lease(current) != lease_id:
                return "superseded"
            expected_revision = int(current["revision"])
            updated = apply_comprehensive_stage_result(
                current,
                stage_id=FINAL_REPORT_STAGE_ID,
                result=dict(result),
                _ordinary_final_authority=coverage_authority,
            )
            try:
                self._store.save(
                    updated,
                    expected_revision=expected_revision,
                    publication_lease_id=lease_id,
                )
            except ComprehensiveRunConflict:
                continue
            return (
                "complete"
                if _text(result.get("status")).casefold()
                in {"complete", "completed", "success", "succeeded", "passed"}
                else "blocked"
            )
        return "failed"

    def _safe_job_update(
        self,
        lease_id: str,
        *,
        status: str,
        started_epoch: float | None = None,
    ) -> None:
        try:
            target = _text(status).casefold()
            current = self._store.load_final_report_job(lease_id)
            current_status = _text(
                current.get("status") if isinstance(current, Mapping) else ""
            ).casefold()
            if current_status in _TERMINAL_JOB_STATUSES and current_status != target:
                return
            self._store.update_final_report_job(
                lease_id,
                status=target,
                started_epoch=started_epoch,
                heartbeat_epoch=time.time(),
                updated_at=_now_iso(),
            )
        except Exception:
            pass


def reset_final_report_publication_tasks_for_tests() -> None:
    with _LOCAL_TASKS_LOCK:
        states = list(_LOCAL_TASKS.values())
        _LOCAL_TASKS.clear()
    for state in states:
        watchdog_stop = state.get("watchdog_stop") if isinstance(state, Mapping) else None
        if isinstance(watchdog_stop, threading.Event):
            watchdog_stop.set()
        stop = state.get("stop") if isinstance(state, Mapping) else None
        if isinstance(stop, threading.Event):
            stop.set()
        if isinstance(state, dict):
            _release_local_task_capacity(state)


__all__ = [
    "DEFAULT_HEARTBEAT_SECONDS",
    "DEFAULT_MAX_PUBLICATION_SECONDS",
    "DEFAULT_MAX_QUEUE_SECONDS",
    "DEFAULT_ORPHAN_SECONDS",
    "FinalReportPublicationCoordinator",
    "VERSION",
    "reset_final_report_publication_tasks_for_tests",
]
