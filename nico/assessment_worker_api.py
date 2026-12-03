"""Bounded worker protocol over the existing durable job and scanner stores."""
from __future__ import annotations

import json
import hmac
import time
import re
import asyncio
from threading import BoundedSemaphore

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from nico.assessment_cpp_production_selection import requester_native_context
from nico.assessment_worker_auth import JOB_ID, verify_worker_token
from nico.assessment_worker_jobs import (
    DispatchAcknowledgementPending, JobConflict, JobIdentity, WorkerJobs, original_dispatch_matches,
)
from nico.storage import STORE, PostgresAdapter

PREFIX = "/internal/assessment-workers"
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_ARTIFACT_REQUEST_BYTES = 12 * 1024 * 1024
_ACTIVE_REQUESTS = BoundedSemaphore(2)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_member")
        result[key] = value
    return result


def _invoke(operation, authority, body, requester_authorized=None):
    if not isinstance(STORE.adapter, PostgresAdapter):
        raise HTTPException(503, "worker_durable_storage_unavailable")
    jobs = WorkerJobs(STORE.adapter)
    job = jobs.get_by_id(authority.job_id)
    if job is None:
        raise HTTPException(404, "worker_job_unavailable")
    if not isinstance(job.get("contract"), dict):
        raise HTTPException(409, "worker_contract_missing")
    identity = JobIdentity(**job["identity"])
    if identity.release_revision != authority.release_revision:
        raise HTTPException(409, "worker_release_mismatch")
    if operation == "claim":
        dispatch = job.get("dispatch") or {}
        recovery = dispatch.get("recovery")
        if recovery:
            from nico.assessment_worker_dispatch_recovery import claim_proof, observed_original
            proof = body.get("dispatch_proof")
            if (set(body) != {"dispatch_proof"} or not isinstance(proof, str) or not re.fullmatch(r"[0-9a-f]{64}", proof)
                    or authority.actor_id != str(recovery["actor_id"])
                    or not hmac.compare_digest(proof, claim_proof(recovery["verifier"], identity.job_id,
                                                                 identity.release_revision, authority.worker_id))):
                raise JobConflict("worker_dispatch_identity_unverified")
            if (dispatch.get("state") in {"unknown", "pending"} and job["status"] == "queued" and job["attempts"] == 0
                    and (dispatch["state"] == "unknown" or time.time() - dispatch["reserved_epoch"] >= 30)):
                try:
                    observed = observed_original(job, authority.worker_id, authority.actor_id)
                except Exception:
                    observed = False
                if observed:
                    jobs.confirm_observed_dispatch(identity, dispatch, observed, authority.worker_id)
                else:
                    # Allow bounded provider propagation. No lease or dispatch is created.
                    remaining = int(job["deadline_epoch"] - time.time())
                    if remaining > 0 and time.time() - dispatch["reserved_epoch"] < 120:
                        raise DispatchAcknowledgementPending(remaining)
                    raise JobConflict("worker_dispatch_identity_unverified")
        elif body:
            raise ValueError("worker_request_invalid")
        result = jobs.claim(identity, authority.worker_id, claim_nonce=authority.nonce_sha256,
                            requester_authorized=requester_authorized)
        if result is None:
            raise JobConflict("worker_job_not_claimable")
    else:
        if requester_native_context(job["identity"]) and not original_dispatch_matches(job, authority.worker_id):
            raise JobConflict("worker_dispatch_identity_unverified")
        lease = body.get("lease_id")
        if not isinstance(lease, str) or not re.fullmatch(r"[0-9a-f]{32}", lease):
            raise ValueError("worker_lease_invalid")
        if operation == "heartbeat" and set(body) == {"lease_id"}:
            result = jobs.heartbeat(identity, lease, worker_id=authority.worker_id)
        elif operation == "fail" and set(body) == {"lease_id", "failure_code", "retryable"}:
            result = jobs.fail(identity, lease, body["failure_code"], retryable=body["retryable"],
                               worker_id=authority.worker_id)
        elif operation == "receipt" and set(body) == {"lease_id", "receipt"}:
            from nico.assessment_worker_receipts import publish_receipt
            result = publish_receipt(jobs, identity, lease, authority.worker_id, body["receipt"])
        elif operation == "artifact" and set(body) == {"lease_id", "artifact"}:
            reference = jobs.put_artifact(identity, lease, authority.worker_id, body["artifact"])
            result = {**job, "artifact": reference}
        else:
            raise ValueError("worker_request_invalid")
    # Return only the job's immutable dispatch contract, ownership and terminal receipt.
    return {key: result[key] for key in ("job_id", "identity", "contract", "limits", "status",
        "attempts", "deadline_epoch", "lease_id", "lease_until_epoch", "receipt_sha256",
        "worker_id", "source_access", "artifact") if key in result}


async def _endpoint(request: Request, job_id: str, operation: str):
    if not JOB_ID.fullmatch(job_id) or operation not in {"claim", "heartbeat", "receipt", "artifact", "fail"}:
        raise HTTPException(404, "worker_route_unavailable")
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "worker_authentication_required")
    if not _ACTIVE_REQUESTS.acquire(blocking=False):
        raise HTTPException(429, "worker_request_capacity_exhausted")
    try:
        return await _authenticated_request(request, job_id, operation, authorization[7:])
    finally:
        _ACTIVE_REQUESTS.release()


async def _authenticated_request(request, job_id, operation, token):
    from nico.self_serve_candidate.native_worker_authority import NativeSessionUnavailable
    try:
        authority = await run_in_threadpool(verify_worker_token, token, job_id)
    except ValueError:
        raise HTTPException(401, "worker_authentication_invalid") from None
    limit = (MAX_ARTIFACT_REQUEST_BYTES if operation == "artifact" else MAX_REQUEST_BYTES if operation == "receipt" else 4096)
    declared = request.headers.get("content-length")
    if declared is not None and (len(declared) > 10 or not declared.isdecimal() or int(declared) > limit):
        raise HTTPException(413, "worker_request_too_large")
    if request.headers.get("content-encoding", "identity") != "identity":
        raise HTTPException(415, "worker_request_encoding_unsupported")
    raw = bytearray()
    try:
        async with asyncio.timeout(15):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > limit:
                    raise HTTPException(413, "worker_request_too_large")
                raw.extend(chunk)
    except TimeoutError:
        raise HTTPException(408, "worker_request_body_timeout") from None
    try:
        body = json.loads(raw, object_pairs_hook=_unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite_json")))
        if not isinstance(body, dict):
            raise ValueError("worker_request_invalid")
        checker = getattr(request.app.state, "requester_native_worker_authorized", None)
        return await run_in_threadpool(_invoke, operation, authority, body, checker)
    except (DispatchAcknowledgementPending, NativeSessionUnavailable) as pending:
        detail = ("worker_dispatch_acknowledgement_pending" if isinstance(pending, DispatchAcknowledgementPending)
                  else "worker_requester_session_pending")
        raise HTTPException(425, detail, headers={
            "Retry-After": "5", "X-NICO-Unclaimed-Seconds": str(pending.args[0])}) from None
    except JobConflict:
        raise HTTPException(409, "worker_job_conflict") from None
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, "worker_receipt_or_request_invalid") from None


def install_assessment_worker_api(app: FastAPI):
    path = PREFIX + "/{job_id}/{operation}"
    if not any(getattr(route, "path", "") == path for route in app.routes):
        app.add_api_route(path, _endpoint, methods=["POST"], include_in_schema=False)
