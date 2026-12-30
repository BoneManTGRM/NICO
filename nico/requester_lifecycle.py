"""Local observations for operator reconciliation. Never provider attestations."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from threading import Event
from uuid import UUID

# A digest of the independently retained cutover scope, not a permission.
# Missing scope disables collection. Only the post-fork ASGI lifespan owns it.
_SCOPE = "NICO_LIFECYCLE_SCOPE_SHA256"
_IDS = ("SERVICE", "ENVIRONMENT", "DEPLOYMENT", "REPLICA")
_active = None
_gap = Event()


def fingerprint(value):
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def requested():
    return _SCOPE in os.environ or "NICO_LIFECYCLE_DATABASE_SHA256" in os.environ or _active is not None or _gap.is_set()


def _runtime():
    scope = os.getenv(_SCOPE, "")
    db = os.getenv("NICO_LIFECYCLE_DATABASE_SHA256", "")
    if not scope or any(not re.fullmatch("[0-9a-f]{64}", v) or v == "0" * 64
                        for v in (scope, db) if v):
        return None
    fields = {"scope_sha256": scope, "database_binding_sha256": db or None}
    for name in _IDS:
        value = os.getenv(f"RAILWAY_{name}_ID", "")
        try:
            identifier = UUID(value)
        except ValueError:
            return None
        if not identifier.int or str(identifier) != value:
            return None
        fields[name.lower() + "_sha256"] = fingerprint(value)
    return fields


def current():
    active = _active
    if active is None or _gap.is_set():
        return None
    pid, observe, startup, runtime = active
    if pid != os.getpid() or _runtime() != runtime:
        _gap.set()
        return None
    view = observe()
    if not view or any(view.get(k) != v for k, v in startup.items()):
        _gap.set()
        return None
    return {**runtime, **startup}


def _record(origin, name, **fields):
    # A failed write can never substitute a memory record or a terminal signal.
    if origin is None:
        return False
    try:
        from nico.operational_observability import emit_operational_event
        from nico.storage import PostgresAdapter, STORE

        if not isinstance(STORE.adapter, PostgresAdapter):
            _gap.set()
            return False
        result = emit_operational_event(
            event_name="requester.lifecycle." + name,
            correlation_id=origin["process_generation"], severity="info",
            outcome="local_observation", metadata={**origin, **fields},
        )
        if result.get("stored") is True:
            return True
    except Exception:
        pass
    _gap.set()
    return False


def start(observe):
    global _active
    runtime = _runtime()
    if runtime is None:
        _gap.set()
        return
    view = observe()
    if view is None or type(view.get("prefill_enabled")) is not bool:
        _gap.set()
        return
    startup = {key: view[key] for key in (
        "process_generation", "application_revision", "entry_veto",
        "requester_routes_registered", "prefill_enabled")}
    if _active is not None and _active[0] == os.getpid():
        raise RuntimeError("ambiguous_requester_process")
    _gap.clear()
    origin = {**runtime, **startup}
    if _record(origin, "startup", startup_at=view["observed_at"]):
        _active = (os.getpid(), observe, startup, runtime)


def stop(observe):
    global _active
    if _active is not None and _active[1] is observe:
        _, _, startup, runtime = _active
        intact = current() is not None
        _active = None
        _gap.set()  # No new scoped work, even if the configuration disappears.
        # Use the original identity to report a gap, never a claim of exit.
        _record({**runtime, **startup}, "lifespan_stopping", evidence_intact=intact,
                physical_exit_verified=False, stopped_accepting_at=datetime.now(timezone.utc).isoformat())


def accepting():
    """Local veto only. A configured generation must never fall back to untracked work."""
    view = current()
    if (view and view["database_binding_sha256"] and view["entry_veto"] is False
            and view["prefill_enabled"] is True and view["requester_routes_registered"] is True):
        return view
    return None


def worker_generation(payload):
    # Replicas can handle successive calls within the SAME deployment. A restart
    # is observed separately and cannot change the original job or lease.
    view = accepting()
    history = payload.get("requester_lifecycle")
    if not view or not isinstance(history, dict) or type(history.get("transitions")) is not list:
        return None
    source = history.get("origin")
    keys = ("scope_sha256", "service_sha256", "environment_sha256", "deployment_sha256",
            "database_binding_sha256", "application_revision")
    if (not isinstance(source, dict) or not payload.get("requester_attempt")
            or source.get("entry_veto") is not False or source.get("prefill_enabled") is not True
            or source.get("requester_routes_registered") is not True
            or any(source.get(k) != view[k] for k in keys)
            or payload["identity"]["release_revision"] != view["application_revision"]):
        return None
    return view


def activity_event(origin, attempt, phase, parent=None):
    if origin is None or origin != current():
        return
    fields = {"attempt_sha256": fingerprint(attempt)}
    if parent is not None:
        fields["parent_sha256"] = fingerprint(parent)
    return _record(origin, phase, **fields)


def request_event(origin, attempt, run_id, request_digest, commit, locale, content):
    if (origin != accepting() or not origin or not run_id
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", request_digest or "")
            or not re.fullmatch(r"[0-9a-f]{40}", commit or "")):
        return False
    fields = dict(attempt_sha256=fingerprint(attempt), run_sha256=fingerprint(run_id),
                  intent_sha256=request_digest[7:], source_commit=commit)
    if locale is None and content is None:
        return _record(origin, "intake_verified", **fields)
    if locale not in ("en", "es-MX") or not isinstance(content, bytes) or not content:
        return False
    # Authorization precedes the HTTP response. It cannot attest to receipt by the client.
    return _record(origin, "download_authorized", **fields, locale=locale,
                   edition_sha256=hashlib.sha256(content).hexdigest())


def worker_transition(origin, payload):
    """Persist with the locked job. Never backfill an earlier generation."""
    if origin is None or origin != worker_generation(payload):
        return
    history = payload["requester_lifecycle"]
    dispatch = payload.get("dispatch") or {}
    worker = dispatch.get("oidc_worker")
    run = dispatch.get("run_id")
    repo = dispatch.get("repository_id")
    bound = (dispatch.get("state") == "accepted" and type(run) is int
             and isinstance(repo, str) and re.fullmatch(r"[1-9][0-9]{0,19}", repo)
             and worker == payload.get("worker_id") == f"github:{repo}:{run}:1")
    if (payload.get("status") not in {"queued", "running", "budget_exhausted", "failed",
                                     "cancelled", "completed"}
            or dispatch.get("state") not in {"pending", "accepted", "rejected", "unknown", None}
            or type(payload.get("attempts")) is not int):
        _gap.set()
        return
    fields = dict(attempt_sha256=fingerprint(payload["requester_attempt"]),
                  job_sha256=fingerprint(payload["job_id"]),
                  lease_sha256=fingerprint(payload["lease_id"]) if payload.get("lease_id") else None,
                  state=payload["status"], dispatch=dispatch.get("state"),
                  attempt_number=payload["attempts"])
    # Keep submission and OIDC observations separate even if the response was
    # lost. Neither an ambiguous submission nor a terminal row retires a worker.
    if dispatch:
        fields["dispatch_sha256"] = fingerprint(dispatch["nonce"])
        if (run is not None and (type(run) is not int or not 1 <= run < 10**20)
                or not isinstance(repo, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", repo)):
            return None
        fields["dispatch_repository_id"] = repo
        fields["submitted_run_id"] = run
        if worker is not None:
            match = re.fullmatch(rf"github:{repo}:([1-9][0-9]{{0,19}}):1", worker)
            if not match:
                return None
            fields["observed_run_id"] = int(match[1])
        fields["observed_worker_sha256"] = fingerprint(worker) if worker else None
    if bound:
        fields.update(repository_id=repo, run_id=run, run_attempt=1)
    # An application terminal status fences lease operations only. Never clear
    # requester_attempt, including on cancellation, timeout or lost dispatch.
    fields["observed_at"] = datetime.now(timezone.utc).isoformat()
    fields["lease_operations_closed"] = payload["status"] in {
        "completed", "cancelled", "failed", "budget_exhausted"}
    fields["sequence"] = len(history["transitions"]) + 1
    history["transitions"].append({**origin, **fields})
    return fields


def record_committed_transition(origin, receipt):
    if origin == current():
        _record(origin, "worker_transition", **receipt)


def renderer_event(state, lease, phase, **fields):
    origin = current()
    original = state.get("lifecycle_origin")
    if not original:
        return
    # Preserve cleanup after a shutdown veto with an explicit evidence gap.
    _record(original, phase, evidence_intact=origin == original, lease_sha256=fingerprint(lease),
            attempt_sha256=state.get("lifecycle_attempt"), **fields)


def drain_binding(origin, observed, counts, elapsed_ms, database, schema, login, role, boot):
    """Keep the DB observation separate from the provider's volume generation."""
    if not origin or origin != current() or not all(
            isinstance(v, str) and v for v in (database, schema, login, role)):
        return None
    from nico.requester_drain import _COUNTS
    if (type(counts) is not dict or set(counts) != set(_COUNTS)
            or any(type(n) is not int or n < 0 for n in counts.values())
            or type(elapsed_ms) is not int or not 0 <= elapsed_ms <= 5000
            or not isinstance(observed, datetime) or observed.tzinfo is None
            or not 0 <= (datetime.now(timezone.utc) - observed).total_seconds() <= 5
            or login != role or not isinstance(boot, datetime) or boot.tzinfo is None or boot > observed):
        return None
    identity = {"scope_sha256": origin["scope_sha256"], "database": fingerprint(database),
                "schema": fingerprint(schema), "runtime": fingerprint(role),
                "login": fingerprint(login), "postgres_started_at": boot.astimezone(timezone.utc).isoformat()}
    # The external scope binds the volume generation and grants. Postgres
    # startup alone does not identify a restore.
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    if fingerprint(encoded) != origin["database_binding_sha256"]:
        return None
    return {**origin, **identity,
            "observed_at": observed.astimezone(timezone.utc).isoformat(),
            "elapsed_ms": elapsed_ms, "counts": counts, "standby": False,
            "rollback": True, "provider_binding": "unverified"}
