"""Internal durable worker ownership, using the existing client_jobs table.

Callers must authorize intake and validate retained artifacts independently.
Completion here records a worker receipt reference, not assessment qualification.
No public endpoint or execution path is enabled by importing this module.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import re
from dataclasses import asdict, dataclass
from typing import Callable
from uuid import uuid4

from nico.requester_activity import ACTIVITY_TABLE_OK
from nico.storage import PostgresAdapter

WORKFLOW = "assessment_worker_job.v1"
TERMINAL = frozenset({"completed", "failed", "cancelled", "budget_exhausted"})
CPP_ARTIFACT_KEYS = frozenset({"project-compilation-database", "project-generated-context", "project-compiler-evidence", "project-static-environment", "project-static-evidence", "project-baseline-evidence", "project-static-clang-fallback", "project-runtime-evidence"})
MAX_CPP_ARTIFACT_RAW_BYTES = 64 * 1024 * 1024
MAX_CPP_ARTIFACT_GZIP_BYTES = 8 * 1024 * 1024


class JobConflict(RuntimeError):
    """A job identity, lease or immutable result no longer matches."""


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class JobIdentity:
    customer_id: str
    project_id: str
    run_id: str
    scan_id: str
    repository_id: str
    revision: str
    contract_sha256: str
    release_revision: str

    def __post_init__(self):
        for value in asdict(self).values():
            if not isinstance(value, str) or not value or len(value) > 512 or value != value.strip():
                raise ValueError("worker_job_identity_invalid")
        for value in (self.revision, self.release_revision):
            if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value):
                raise ValueError("worker_job_revision_invalid")
        if not re.fullmatch(r"[0-9a-f]{64}", self.contract_sha256):
            raise ValueError("worker_job_contract_digest_invalid")

    @property
    def job_id(self) -> str:
        return "workerjob_" + _digest(asdict(self))


@dataclass(frozen=True)
class JobLimits:
    max_attempts: int
    wall_seconds: int
    lease_seconds: int

    def __post_init__(self):
        # API ceilings, not a grant of mission spending or execution resources.
        if any(type(value) is not int for value in asdict(self).values()):
            raise ValueError("worker_job_limits_invalid")
        bounds = ((self.max_attempts, 1, 10), (self.wall_seconds, 1, 21600),
                  (self.lease_seconds, 1, min(300, self.wall_seconds)))
        if any(type(value) is not int or not lower <= value <= upper for value, lower, upper in bounds):
            raise ValueError("worker_job_limits_invalid")


class WorkerJobs:
    def __init__(self, adapter: PostgresAdapter):
        if not isinstance(adapter, PostgresAdapter):
            raise TypeError("worker_jobs_require_durable_postgres")
        self.adapter = adapter

    @staticmethod
    def _now(connection) -> float:
        return float(connection.execute("SELECT extract(epoch FROM clock_timestamp()) AS epoch").fetchone()["epoch"])

    @staticmethod
    def _scope(identity: JobIdentity) -> tuple:
        return (identity.job_id, identity.customer_id, identity.project_id, WORKFLOW)

    def _read(self, connection, identity: JobIdentity, *, lock=False):
        row = connection.execute(
            "SELECT payload FROM client_jobs WHERE job_id=%s AND customer_id=%s "
            "AND project_id=%s AND payload->>'workflow'=%s" + (" FOR UPDATE" if lock else ""),
            self._scope(identity),
        ).fetchone()
        if row is None:
            return None
        payload = row["payload"]
        if payload.get("identity") != asdict(identity) or payload.get("job_id") != identity.job_id:
            raise JobConflict("worker_job_identity_conflict")
        return payload

    def get(self, identity: JobIdentity) -> dict | None:
        with self.adapter._connect() as connection:
            return self._read(connection, identity)

    def get_by_id(self, job_id: str) -> dict | None:
        """Lookup only after authenticating the token's exact job audience."""
        if not re.fullmatch(r"workerjob_[0-9a-f]{64}", job_id):
            raise ValueError("worker_job_id_invalid")
        stored = self.adapter.get("client_jobs", job_id)
        if stored is None or stored.get("workflow") != WORKFLOW:
            return None
        identity = JobIdentity(**stored["identity"])
        if identity.job_id != job_id:
            raise JobConflict("worker_job_identity_conflict")
        return self.get(identity)

    def enqueue(self, identity: JobIdentity, limits: JobLimits, *, contract=None, scan=None, parent_scan=None) -> dict:
        if contract is not None and (not isinstance(contract, dict) or _digest(contract) != identity.contract_sha256):
            raise ValueError("worker_job_contract_mismatch")
        if scan is not None:
            if contract is None or any(scan.get(key) != value for key, value in {
                "scan_id": identity.scan_id, "customer_id": identity.customer_id,
                "project_id": identity.project_id, "run_id": identity.run_id,
                "repository": identity.repository_id, "snapshot_commit_sha": identity.revision,
                "worker_job_id": identity.job_id, "status": "queued",
            }.items()):
                raise ValueError("worker_job_scan_mismatch")
        if parent_scan is not None:
            from nico.assessment_cpp_integration import _identity
            if scan is None or parent_scan.get('status') != 'queued':
                raise ValueError('worker_job_parent_invalid')
            _identity(parent_scan, scan, {'job_id': identity.job_id,
                      'identity': asdict(identity), 'contract': contract})
        with self.adapter._connect() as connection:
            now = self._now(connection)
            payload = {
                "job_id": identity.job_id, "workflow": WORKFLOW,
                "identity": asdict(identity), "limits": asdict(limits),
                "customer_id": identity.customer_id, "project_id": identity.project_id,
                "status": "queued", "attempts": 0,
                "deadline_epoch": now + limits.wall_seconds,
                "lease_id": "", "lease_until_epoch": 0, "worker_id": "",
                "receipt_sha256": "", "failure_code": "",
            }
            if contract is not None:
                payload["contract"] = contract
            if scan is not None:
                from nico.requester_activity import retain_attempt, attempt_origin, require_current_attempt

                # Same primary, same transaction as the insert-only job identity.
                # Do not ship the local activity key in the public worker projection.
                attempt = retain_attempt()
                if attempt is not None:
                    require_current_attempt()
                    payload["requester_attempt"] = attempt
                    origin = attempt_origin()
                    if origin:
                        payload["requester_lifecycle"] = {"origin": origin, "transitions": []}
                    self._require_original_attempt(connection, payload)
                payload["source_access"] = {"mode": scan.get("provider_access_mode"),
                                            "credential_used": scan.get("provider_credential_used")}
            connection.execute(
                "INSERT INTO client_jobs(job_id,customer_id,project_id,status,payload,created_at,updated_at) "
                "VALUES(%s,%s,%s,%s,%s,clock_timestamp(),clock_timestamp()) "
                "ON CONFLICT(job_id) DO NOTHING",
                (identity.job_id, identity.customer_id, identity.project_id, "queued", self.adapter._jsonb(payload)),
            )
            existing = self._read(connection, identity, lock=True)
            if (existing is None or existing["limits"] != asdict(limits)
                    or existing.get("requester_attempt") != payload.get("requester_attempt")
                    or self._generation(existing) != self._generation(payload)
                    or existing.get("contract") != contract
                    or existing.get("source_access") != payload.get("source_access")):
                raise JobConflict("worker_job_enqueue_conflict")
            if scan is not None:
                connection.execute(
                    "INSERT INTO scanner_runs(scan_id,customer_id,project_id,status,payload,created_at,updated_at) "
                    "VALUES(%s,%s,%s,'queued',%s,clock_timestamp(),clock_timestamp()) ON CONFLICT DO NOTHING",
                    (identity.scan_id, identity.customer_id, identity.project_id, self.adapter._jsonb(scan)),
                )
                stored = connection.execute("SELECT payload FROM scanner_runs WHERE scan_id=%s FOR UPDATE",
                                            (identity.scan_id,)).fetchone()
                if stored is None or stored["payload"].get("worker_job_id") != identity.job_id:
                    raise JobConflict("worker_job_scan_conflict")
                if parent_scan is not None:
                    from nico.assessment_cpp_integration import _identity
                    _identity(parent_scan, stored['payload'], existing)
                    inserted = connection.execute(
                        "INSERT INTO scanner_runs(scan_id,customer_id,project_id,status,payload,created_at,updated_at) "
                        "VALUES(%s,%s,%s,'queued',%s,clock_timestamp(),clock_timestamp()) "
                        "ON CONFLICT DO NOTHING RETURNING scan_id",
                        (parent_scan['scan_id'], identity.customer_id, identity.project_id,
                         self.adapter._jsonb(parent_scan)),
                    ).fetchone()
                    parent_row = connection.execute("SELECT payload FROM scanner_runs WHERE scan_id=%s FOR UPDATE",
                                                    (parent_scan['scan_id'],)).fetchone()
                    if parent_row is None:
                        raise JobConflict('worker_job_parent_missing')
                    _identity(parent_row['payload'], stored['payload'], existing)
                    return {**existing, 'parent_created': inserted is not None}
            return existing

    def _change(self, identity: JobIdentity, operation: Callable):
        with self.adapter._connect() as connection:
            payload = self._read(connection, identity, lock=True)
            if payload is None:
                raise JobConflict("worker_job_missing")
            from nico import requester_lifecycle as lifecycle

            def transition():
                dispatch = payload.get("dispatch") or {}
                return (payload["status"], payload["attempts"], dispatch.get("state"),
                        dispatch.get("run_id"), dispatch.get("oidc_worker"))

            origin = self._generation(payload)
            if origin:
                self._require_original_attempt(connection, payload)
            before = transition() if origin else None
            # Read database time after acquiring ownership lock, not before waiting.
            result, changed = operation(payload, self._now(connection), connection)
            receipt = None
            if changed:
                if origin and before != transition():
                    receipt = lifecycle.worker_transition(origin, payload)
                    if receipt is None:
                        raise JobConflict("worker_generation_unconfirmed")
                connection.execute(
                    "UPDATE client_jobs SET status=%s,payload=%s,updated_at=clock_timestamp() "
                    "WHERE job_id=%s AND customer_id=%s AND project_id=%s AND payload->>'workflow'=%s",
                    (payload["status"], self.adapter._jsonb(payload), *self._scope(identity)),
                )
                if payload.get("contract") and payload["status"] != "completed":
                    row = connection.execute("SELECT payload FROM scanner_runs WHERE scan_id=%s FOR UPDATE",
                                             (identity.scan_id,)).fetchone()
                    scan = row["payload"] if row else None
                    if scan is None or scan.get("worker_job_id") != identity.job_id:
                        raise JobConflict("worker_job_scan_conflict")
                    scan.update(status=("failed" if payload["status"] == "budget_exhausted" else payload["status"]),
                                current_stage="worker_" + payload["status"],
                                worker_failure_code=payload.get("failure_code", ""))
                    connection.execute("UPDATE scanner_runs SET status=%s,payload=%s,updated_at=clock_timestamp() "
                                       "WHERE scan_id=%s", (scan["status"], self.adapter._jsonb(scan), identity.scan_id))
            # Publication callbacks share this transaction. A veto during the
            # callback rolls back its writes along with the worker mutation.
            if self._generation(payload) != origin:
                raise JobConflict("worker_generation_changed")
        if receipt:
            lifecycle.record_committed_transition(origin, receipt)
        return result

    @staticmethod
    def _generation(payload):
        from nico import requester_lifecycle as lifecycle
        if "requester_lifecycle" in payload or ("requester_attempt" in payload and lifecycle.requested()):
            origin = lifecycle.worker_generation(payload)
            if origin is None:
                raise JobConflict("worker_generation_unconfirmed")
            return origin
        return None

    @staticmethod
    def _require_original_attempt(connection, payload):
        # A restarted process must not adopt an old requester job as a
        # specialist job. A matching ID prefix alone does not imply requester.
        from nico.self_serve_candidate.run_identity import is_requester_run_id

        run_id = payload["identity"]["run_id"]
        if "requester_attempt" in payload:
            from nico.postgres_schema_authority import (
                lock_requester_attempt, preprovisioned_postgres,
            )

            if preprovisioned_postgres():
                if not lock_requester_attempt(connection, payload["requester_attempt"]):
                    raise JobConflict("worker_activity_unconfirmed")
            elif connection.execute(
                "SELECT 1 FROM nico_requester_activity WHERE attempt=%s "
                f"AND {ACTIVITY_TABLE_OK} FOR KEY SHARE",
                (payload["requester_attempt"],),
            ).fetchone() is None:
                raise JobConflict("worker_activity_unconfirmed")
        elif is_requester_run_id(run_id):
            row = connection.execute(
                "SELECT NOT row_security_active('nico_comprehensive_intake_reservations') "
                "AND NOT EXISTS (SELECT 1 FROM nico_comprehensive_intake_reservations "
                "WHERE run_id=%s AND payload ? 'requester_binding') AS unbound", (run_id,),
            ).fetchone()
            if not row or row["unbound"] is not True:
                raise JobConflict("worker_activity_missing")

    def reserve_dispatch(self, identity: JobIdentity, repository: str, *, authentication_mode=None,
                         repository_id=None) -> str | None:
        """Commit one launch reservation before any external submission.

        A crashed pending reservation is ambiguous, never permission to resend.
        Explicit operator recovery must reconcile the provider run first.
        """
        if (not isinstance(repository, str) or not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repository)
                or authentication_mode not in {None, 'github_app_installation', 'server_token', 'unavailable'}):
            raise ValueError('worker_dispatch_repository_invalid')

        def operation(payload, now, _connection):
            if (payload.get('dispatch') is not None or payload['status'] != 'queued'
                    or now >= payload['deadline_epoch']):
                return None, False
            self._require_original_attempt(_connection, payload)
            nonce = uuid4().hex
            payload['dispatch'] = {'nonce': nonce, 'repository': repository,
                'state': 'pending', 'reserved_epoch': now, 'run_id': None,
                'authentication_mode': authentication_mode}
            if 'requester_attempt' in payload:
                if not isinstance(repository_id, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', repository_id):
                    raise JobConflict('worker_dispatch_repository_unconfirmed')
                payload['dispatch']['repository_id'] = repository_id
            return nonce, True
        return self._change(identity, operation)

    def finish_dispatch(self, identity: JobIdentity, nonce: str, state: str, *, run_id=None) -> dict:
        if (not isinstance(nonce, str) or not re.fullmatch(r'[0-9a-f]{32}', nonce)
                or state not in {'accepted', 'rejected', 'unknown'}
                or (run_id is not None and (type(run_id) is not int or not 1 <= run_id < 10**20))
                or (run_id is not None and state != 'accepted')):
            raise ValueError('worker_dispatch_result_invalid')

        def operation(payload, now, _connection):
            dispatch = payload.get('dispatch') or {}
            outcome = state
            if 'requester_attempt' in payload and state == 'accepted':
                expected = f"github:{dispatch.get('repository_id')}:{run_id}:1"
                if run_id is None or dispatch.get('oidc_worker', expected) != expected:
                    outcome = 'unknown'
            if dispatch.get('nonce') != nonce:
                raise JobConflict('worker_dispatch_reservation_conflict')
            if dispatch.get('state') != 'pending':
                if dispatch.get('state') == outcome and dispatch.get('run_id') == run_id:
                    return payload, False
                raise JobConflict('worker_dispatch_result_conflict')
            # Mutate the freshly locked row; never replace a racing lease or receipt.
            payload['dispatch'] = {**dispatch, 'state': outcome, 'finished_epoch': now, 'run_id': run_id}
            if state == 'rejected' and payload['status'] == 'queued' and payload['attempts'] == 0:
                payload.update(status='failed', failure_code='worker_dispatch_rejected')
            return payload, True
        return self._change(identity, operation)

    def claim(self, identity: JobIdentity, worker_id: str, *, claim_nonce: str | None = None,
              authority=None) -> dict | None:
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 256:
            raise ValueError("worker_id_invalid")

        if claim_nonce is not None and not re.fullmatch(r"[0-9a-f]{64}", claim_nonce):
            raise ValueError("worker_nonce_invalid")

        def operation(payload, now, _connection):
            self._require_original_attempt(_connection, payload)
            if "requester_attempt" in payload:
                # Only the job-scoped, release-checked GitHub OIDC claim supplies
                # run_attempt. Neither a dispatch response nor a lease count does.
                from nico.assessment_worker_auth import WorkerAuthority

                dispatch = payload.get("dispatch") or {}
                if (not isinstance(authority, WorkerAuthority) or not claim_nonce
                        or authority != WorkerAuthority(identity.job_id, identity.release_revision,
                                                        worker_id, claim_nonce)
                        or not re.fullmatch(r"github:[1-9][0-9]{0,19}:[1-9][0-9]{0,19}:1", worker_id)):
                    raise JobConflict("worker_authority_unconfirmed")
                _, repository_id, run_id, _ = worker_id.split(":")
                if (dispatch.get("repository_id") != repository_id
                        or dispatch.get("state") not in {"pending", "unknown", "accepted"}
                        or dispatch.get("run_id") not in (None, int(run_id))
                        or dispatch.get("oidc_worker", worker_id) != worker_id):
                    raise JobConflict("worker_dispatch_identity_conflict")
                # Preserve even an early or late authenticated observation without
                # upgrading ambiguous dispatch to acceptance or issuing a lease.
                first = "oidc_worker" not in dispatch
                dispatch["oidc_worker"] = worker_id
                if (dispatch.get("state") != "accepted" or dispatch.get("run_id") is None
                        or payload["status"] in TERMINAL or now >= payload["deadline_epoch"]):
                    return None, first
                if payload["attempts"]:
                    if (payload["status"] == "running" and now < payload["lease_until_epoch"]
                            and payload.get("claim_nonce") == claim_nonce and payload["worker_id"] == worker_id):
                        return payload, False
                    return None, False
            if payload["status"] in TERMINAL:
                return None, False
            if now >= payload["deadline_epoch"]:
                payload["status"] = "budget_exhausted"
                return None, True
            if payload["status"] == "running" and now < payload["lease_until_epoch"]:
                if (claim_nonce and payload.get("claim_nonce") == claim_nonce
                        and payload["worker_id"] == worker_id):
                    return payload, False  # lost claim response; same active ownership
                return None, False
            if claim_nonce and claim_nonce in payload.get("used_claim_nonces", []):
                raise JobConflict("worker_claim_replay")
            if payload["attempts"] >= payload["limits"]["max_attempts"]:
                payload["status"] = "failed"
                payload["failure_code"] = "attempt_budget_exhausted"
                return None, True
            if payload["status"] not in {"running", "queued"}:
                raise JobConflict("worker_job_status_invalid")
            payload.update(status="running", attempts=payload["attempts"] + 1,
                           worker_id=worker_id, lease_id=uuid4().hex,
                           lease_until_epoch=min(now + payload["limits"]["lease_seconds"], payload["deadline_epoch"]))
            if claim_nonce:
                payload["claim_nonce"] = claim_nonce
                payload["used_claim_nonces"] = [*payload.get("used_claim_nonces", []), claim_nonce]
            return payload, True

        return self._change(identity, operation)

    def poll(self, identity: JobIdentity) -> dict:
        """Reconcile a vanished owner without dispatching or resetting budgets."""
        def operation(payload, now, _connection):
            if payload["status"] in TERMINAL:
                return payload, False
            if now >= payload["deadline_epoch"]:
                payload.update(status="budget_exhausted", failure_code="wall_budget_exhausted",
                               lease_until_epoch=0)
            elif payload["status"] == "running" and now >= payload["lease_until_epoch"]:
                exhausted = payload["attempts"] >= payload["limits"]["max_attempts"]
                payload.update(status="failed" if exhausted or "requester_attempt" in payload else "queued",
                               lease_until_epoch=0,
                               failure_code="attempt_budget_exhausted" if exhausted else "worker_lease_expired")
            else:
                return payload, False
            return payload, True
        return self._change(identity, operation)

    @staticmethod
    def _owned(payload, lease_id, now, worker_id=None):
        if (not lease_id or payload["status"] != "running" or payload["lease_id"] != lease_id
                or now >= min(payload["lease_until_epoch"], payload["deadline_epoch"])
                or (payload.get("contract") is not None and worker_id is None)
                or (worker_id is not None and payload["worker_id"] != worker_id)):
            raise JobConflict("worker_job_lease_conflict")

    def heartbeat(self, identity: JobIdentity, lease_id: str, *, worker_id=None) -> dict:
        def operation(payload, now, _connection):
            self._owned(payload, lease_id, now, worker_id)
            payload["lease_until_epoch"] = min(now + payload["limits"]["lease_seconds"], payload["deadline_epoch"])
            return payload, True
        return self._change(identity, operation)

    def put_artifact(self, identity: JobIdentity, lease_id: str, worker_id: str, artifact: dict) -> dict:
        """Verify and retain one large configure-first native artifact under the active lease.

        The request carries gzip bytes in base64 only because the authenticated worker API is JSON.
        The 12 MiB HTTP envelope is transport encoding only; compressed evidence itself remains capped
        at 8 MiB and raw evidence at 64 MiB. Replays of identical bytes are idempotent.
        """
        required = {"key", "raw_sha256", "raw_bytes", "gzip_sha256", "gzip_bytes", "compressed"}
        if (not isinstance(artifact, dict) or set(artifact) != required
                or artifact.get("key") not in CPP_ARTIFACT_KEYS
                or not isinstance(artifact.get("raw_sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", artifact["raw_sha256"]) is None
                or not isinstance(artifact.get("gzip_sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", artifact["gzip_sha256"]) is None
                or type(artifact.get("raw_bytes")) is not int or not 1 <= artifact["raw_bytes"] <= MAX_CPP_ARTIFACT_RAW_BYTES
                or type(artifact.get("gzip_bytes")) is not int or not 1 <= artifact["gzip_bytes"] <= MAX_CPP_ARTIFACT_GZIP_BYTES
                or not isinstance(artifact.get("compressed"), str)):
            raise ValueError("worker_artifact_request_invalid")
        try:
            compressed = base64.b64decode(artifact["compressed"], validate=True)
        except (ValueError, TypeError):
            raise ValueError("worker_artifact_encoding_invalid") from None
        if (len(compressed) != artifact["gzip_bytes"]
                or hashlib.sha256(compressed).hexdigest() != artifact["gzip_sha256"]):
            raise ValueError("worker_artifact_compressed_digest_invalid")
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(compressed), mode="rb") as stream:
                raw = stream.read(artifact["raw_bytes"] + 1)
        except (gzip.BadGzipFile, EOFError, OSError):
            raise ValueError("worker_artifact_gzip_invalid") from None
        if (len(raw) != artifact["raw_bytes"]
                or hashlib.sha256(raw).hexdigest() != artifact["raw_sha256"]):
            raise ValueError("worker_artifact_raw_digest_invalid")

        def operation(payload, now, connection):
            self._owned(payload, lease_id, now, worker_id)
            if (payload.get("contract") or {}).get("profile") != "cpp-configure-first-v2":
                raise JobConflict("worker_artifact_profile_invalid")
            from nico.scanner_raw_artifact_storage_v1 import ScannerArtifactStore
            binding = {"run_id": identity.run_id, "scan_id": identity.scan_id,
                "customer_id": identity.customer_id, "project_id": identity.project_id,
                "repository": identity.repository_id, "commit_sha": identity.revision,
                "scanner_name": "cppcheck:" + artifact["key"]}
            artifact_id = ScannerArtifactStore(self.adapter._connect).put_in_transaction(
                connection, binding, compressed, artifact["raw_sha256"])
            reference = {"artifact_id": artifact_id, "key": artifact["key"],
                "sha256": artifact["raw_sha256"], "gzip_sha256": artifact["gzip_sha256"],
                "retained_bytes": artifact["raw_bytes"], "gzip_bytes": artifact["gzip_bytes"],
                "storage_backend": "postgres"}
            retained = payload.setdefault("native_artifacts", {})
            existing = retained.get(artifact["key"])
            if existing is not None and existing != reference:
                raise JobConflict("worker_artifact_immutable_conflict")
            changed = existing is None
            retained[artifact["key"]] = reference
            return reference, changed
        return self._change(identity, operation)

    def complete(self, identity: JobIdentity, lease_id: str, receipt_sha256: str, *, worker_id=None, publish=None) -> dict:
        """Bind an already retained/validated receipt; does not validate its bytes."""
        if not isinstance(receipt_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", receipt_sha256):
            raise ValueError("worker_job_receipt_digest_invalid")

        def operation(payload, now, connection):
            if payload.get("contract") is not None and (worker_id is None or publish is None):
                raise JobConflict("worker_job_verified_publication_required")
            if (payload["status"] == "completed" and payload["lease_id"] == lease_id
                    and payload["receipt_sha256"] == receipt_sha256
                    and (worker_id is None or payload["worker_id"] == worker_id)):
                return payload, False
            self._owned(payload, lease_id, now, worker_id)
            if publish is not None:
                # The caller validates bytes before this transaction. Publication
                # shares the locked job's transaction and rolls back on any error.
                publish(connection, payload)
                self._owned(payload, lease_id, self._now(connection), worker_id)
            payload.update(status="completed", receipt_sha256=receipt_sha256)
            return payload, True
        return self._change(identity, operation)

    def fail(self, identity: JobIdentity, lease_id: str, failure_code: str, *, retryable: bool, worker_id=None) -> dict:
        if not isinstance(failure_code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", failure_code):
            raise ValueError("worker_job_failure_code_invalid")
        if type(retryable) is not bool:
            raise ValueError("worker_job_retryability_invalid")

        def operation(payload, now, _connection):
            self._owned(payload, lease_id, now, worker_id)
            requeue = (retryable and "requester_attempt" not in payload
                       and payload["attempts"] < payload["limits"]["max_attempts"])
            payload.update(status=("queued" if requeue else "failed"),
                           failure_code=failure_code, lease_until_epoch=0)
            return payload, True
        return self._change(identity, operation)

    def cancel(self, identity: JobIdentity, *, publish=None) -> bool:
        def operation(payload, _now, connection):
            if publish is not None:
                publish(connection, payload)
            if payload["status"] in TERMINAL:
                return payload["status"] == "cancelled", False
            payload.update(status="cancelled", lease_until_epoch=0)
            return True, True
        return self._change(identity, operation)
