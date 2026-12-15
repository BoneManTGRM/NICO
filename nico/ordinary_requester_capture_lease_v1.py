"""Bind the Ordinary requester stage to its authorized continuation.

Trusted inputs are the verified requester continuation's BoundRun and the
canonical service's validated preclaim/claimed records. No HTTP payload,
persisted report, generic authorization attestation or stage marker alone is
authority. The requester resolver never grants operator or legacy runs.
The worker transport below accepts an independently verified specialist
lease for the same bounded local measurement only.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from hmac import compare_digest
import math
import re
from threading import Event
import time
from types import MappingProxyType
from typing import TYPE_CHECKING

from nico.exact_source_python_measurement_v1 import NICO, RunBinding
from nico.ordinary_specialist_capture_v1 import SpecialistCaptureLease
from nico.repository_snapshot import repository_snapshot_id
from nico.self_serve_candidate.provider_download import RepositoryScope
from nico.self_serve_candidate.run_identity import is_requester_run_id

if TYPE_CHECKING:
    from nico.self_serve_candidate.report_store import BoundRun

STAGE = "repository_and_delivery_evidence"
_PREVIOUS = ("authorization_and_scope", "immutable_repository_snapshot")
_IDENTIFIERS = ("run_id", "repository", "commit_sha", "customer_id", "project_id", "evidence_ledger_id")
_OID = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_TICKET = re.compile(r"stagepub_[0-9a-f]{32}")
_REQUEST_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class OrdinaryCaptureLease:
    binding: RunBinding
    snapshot_id: str
    ticket_id: str
    revision: int
    integrity: str

    def __reduce_ex__(self, protocol):
        raise TypeError("ordinary_capture_lease_not_serializable")


def _matches(pattern: re.Pattern, value: object) -> bool:
    return type(value) is str and pattern.fullmatch(value) is not None


def _positive(value: object) -> bool:
    return type(value) is int and 0 < value < 2**63


def _anonymous(record: Mapping) -> bool:
    return (record.get("repository_provider") == "github"
            and record.get("provider_access_mode") == "anonymous_public"
            and record.get("provider_credential_used") is False)


def _exact_snapshot(snapshot: Mapping, binding: RunBinding, snapshot_id: str) -> bool:
    return (snapshot.get("status") == "attached"
            and snapshot.get("exact_commit_verified") is True
            and snapshot.get("expected_commit_sha") == binding.commit_sha
            and snapshot.get("provider") == "github"
            and snapshot.get("provider_instance") == "github.com"
            and snapshot.get("provider_access_observed") is True
            and snapshot.get("access_mode") == "anonymous_public"
            and snapshot.get("credential_used") is False
            and snapshot.get("snapshot_id") == snapshot_id
            and snapshot.get("tree_sha") == binding.snapshot_tree_sha
            and all(snapshot.get(field) == getattr(binding, field) for field in _IDENTIFIERS
                    if field != "evidence_ledger_id"))


def _owns_claim(record: Mapping, *, ticket_id: str, binding: RunBinding) -> bool:
    marker = record["stage_results"][STAGE]
    execution = marker["stage_execution"]
    return (record.get("service_id") == "comprehensive"
            and record.get("current_stage") == STAGE and record.get("status") == "running"
            and record.get("terminal") is False and _anonymous(record)
            and tuple(record["completed_stages"]) == _PREVIOUS
            and all(record["identity"].get(field) == getattr(binding, field) for field in _IDENTIFIERS)
            and marker.get("stage_id") == STAGE and marker.get("status") == "running"
            and marker.get("reason") == "comprehensive_stage_background_execution_in_progress"
            and all(marker.get(field) == getattr(binding, field)
                    for field in ("run_id", "repository", "commit_sha", "evidence_ledger_id"))
            and execution.get("mode") == "canonical_detached_stage_execution"
            and execution.get("stage_id") == STAGE and execution.get("lease_id") == ticket_id)


def resolve_capture_lease(
    *, authorized_requester_run: BoundRun | None, canonical_before_claim: Mapping,
    canonical_committed_claim: Mapping, worker_ticket_id: str,
) -> OrdinaryCaptureLease | None:
    """Join the same locked requester approval with a successful canonical CAS.

    The BoundRun must be the return of the app's live standing and retained
    admission checks under the existing continuation lock, NOT just the output
    of the DB join. Pass None if the requester wrapper yielded only a bool.
    """
    from nico.self_serve_candidate.report_store import BoundRun

    try:
        run = authorized_requester_run
        if (type(run) is not BoundRun or not is_requester_run_id(run.run_id)
                or type(run.scope) is not RepositoryScope or not all(_positive(x) for x in
                   (run.actor_id, run.scope.app_id, run.scope.installation_id, run.scope.repository_id))
                or type(run.repository) is not str or run.repository.casefold() != NICO
                or not _matches(_OID, run.commit) or run.commit == "0" * 40
                or not _matches(_REQUEST_DIGEST, run.request_digest)
                or not _positive(run.revision) or not _matches(_DIGEST, run.integrity)
                or run.terminal is not False or run.status not in ("ready", "running")
                or not _matches(_TICKET, worker_ticket_id)):
            return None
        before, claim = canonical_before_claim, canonical_committed_claim
        source = before["stage_results"][_PREVIOUS[-1]]
        snapshot = source["snapshot"]
        tree_sha = snapshot["tree_sha"]
        if not _matches(_OID, tree_sha) or tree_sha == "0" * 40:
            return None
        binding = RunBinding(
            run.repository, run.run_id, run.commit, tree_sha,
            "ledger_comprehensive_" + run.run_id.removeprefix("comprun_"),
            f"github-user-{run.actor_id}", f"github-repository-{run.scope.repository_id}",
        )
        snapshot_id = repository_snapshot_id(run.run_id, run.repository)
        if (before.get("service_id") != "comprehensive" or before.get("status") != run.status
                or before.get("terminal") is not False or not _anonymous(before)
                or not _positive(before["revision"]) or before["revision"] != run.revision
                or not _matches(_DIGEST, before["integrity_sha256"])
                or not compare_digest(before["integrity_sha256"], run.integrity)
                or tuple(before["completed_stages"]) != _PREVIOUS
                or any(before["identity"].get(field) != getattr(binding, field) for field in _IDENTIFIERS)
                or source.get("stage_id") != _PREVIOUS[-1] or source.get("status") != "complete"
                or any(source.get(field) != getattr(binding, field)
                       for field in ("run_id", "repository", "commit_sha", "evidence_ledger_id"))
                or not _exact_snapshot(snapshot, binding, snapshot_id)
                or not _positive(claim["revision"]) or claim["revision"] != run.revision + 1
                or not _matches(_DIGEST, claim["integrity_sha256"])
                or compare_digest(claim["integrity_sha256"], run.integrity)
                or claim["stage_results"][_PREVIOUS[-1]] != source
                or not _owns_claim(claim, ticket_id=worker_ticket_id, binding=binding)):
            return None
        return OrdinaryCaptureLease(binding, snapshot_id, worker_ticket_id,
                                    claim["revision"], claim["integrity_sha256"])
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, RecursionError):
        return None


def live_capture_lease(lease):
    return (type(lease) is OrdinaryCaptureLease
            or (type(lease) is SpecialistCaptureLease and lease.continuation.live()))


def verified_capture_binding(
    lease: OrdinaryCaptureLease | SpecialistCaptureLease | None, *, worker_ticket_id: str,
    canonical_claim: Mapping, acquired_snapshot: Mapping, client: object,
    now_monotonic: float, existing_deadline: float,
) -> RunBinding | None:
    """Bind the out-of-band lease to the worker claim and actual source client.

    Pass the exact service-owned running claim, not request JSON. The existing
    coordinator's publication CAS must still establish ownership on result commit.
    """
    from nico.hosted_assessment import GitHubAssessmentClient

    try:
        if (not live_capture_lease(lease) or lease.ticket_id != worker_ticket_id
                or type(now_monotonic) not in {int, float} or type(existing_deadline) not in {int, float}
                or not math.isfinite(now_monotonic) or not math.isfinite(existing_deadline)
                or now_monotonic >= existing_deadline
                or type(client) is not GitHubAssessmentClient
                or client.access_mode != "anonymous_public" or client.credential_used is not False
                or not isinstance(client.headers, Mapping)
                or any(type(name) is not str or name.casefold() == "authorization" for name in client.headers)
                or canonical_claim["revision"] != lease.revision
                or not _matches(_DIGEST, canonical_claim["integrity_sha256"])
                or not compare_digest(canonical_claim["integrity_sha256"], lease.integrity)
                or not _owns_claim(canonical_claim, ticket_id=worker_ticket_id, binding=lease.binding)
                or not _exact_snapshot(acquired_snapshot, lease.binding, lease.snapshot_id)):
            return None
        return lease.binding
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, RecursionError):
        return None


@dataclass(frozen=True, slots=True)
class OrdinaryCaptureWorkerClaim:
    """Same-worker capability. Never add to context, logs, or results."""

    lease: OrdinaryCaptureLease | SpecialistCaptureLease
    worker_ticket_id: str
    canonical_claim: Mapping = field(repr=False)
    existing_deadline: float
    _revoked: Event = field(repr=False, compare=False)

    def __reduce_ex__(self, protocol):
        raise TypeError("ordinary_capture_claim_not_serializable")


_ACTIVE_CLAIM: ContextVar[OrdinaryCaptureWorkerClaim | None] = ContextVar(
    "nico_exact_ordinary_capture_worker", default=None,
)


def current_ordinary_capture_claim() -> OrdinaryCaptureWorkerClaim | None:
    active = _ACTIVE_CLAIM.get()
    if (active is not None and not active._revoked.is_set() and live_capture_lease(active.lease)
            and time.monotonic() < active.existing_deadline):
        return active
    return None


def remaining_ordinary_capture_seconds() -> float | None:
    """No claim is distinct from a worker whose claim has expired."""
    active = _ACTIVE_CLAIM.get()
    if active is None:
        return None
    if active._revoked.is_set() or not live_capture_lease(active.lease):
        return 0.0
    return max(0.0, active.existing_deadline - time.monotonic())


def _claim_projection(record: Mapping) -> Mapping:
    marker = record["stage_results"][STAGE]
    scope = ("service_id", "current_stage", "status", "terminal", "revision", "integrity_sha256",
             "repository_provider", "provider_access_mode", "provider_credential_used")
    return MappingProxyType({
        **{key: record[key] for key in scope},
        "identity": MappingProxyType({key: record["identity"][key] for key in _IDENTIFIERS}),
        "completed_stages": tuple(record["completed_stages"]),
        "stage_results": MappingProxyType({
            STAGE: MappingProxyType({
                **{key: marker[key] for key in ("stage_id", "status", "reason", "run_id",
                                               "repository", "commit_sha", "evidence_ledger_id")},
                "stage_execution": MappingProxyType({
                    key: marker["stage_execution"][key] for key in ("mode", "stage_id", "lease_id")
                }),
            }),
        }),
    })


def execute_with_ordinary_capture_claim(
    *, executor, context: Mapping, lease: OrdinaryCaptureLease | SpecialistCaptureLease, worker_ticket_id: str,
    canonical_claim: Mapping, timeout_seconds: int, execute_stage,
):
    """Place the lease inside the existing timeout worker, not in its payload."""
    from nico.comprehensive_stage_background_v2 import _claim_time_remaining

    execution = canonical_claim["stage_results"][STAGE]["stage_execution"]
    start = time.monotonic()
    deadline = start + min(timeout_seconds, _claim_time_remaining(execution))
    specialist = type(lease) is SpecialistCaptureLease
    if specialist:
        deadline = min(deadline, lease.continuation.deadline)
    expired = "specialist_capture_claim_expired" if specialist else "ordinary_capture_claim_expired"
    if not live_capture_lease(lease) or not math.isfinite(deadline) or deadline <= time.monotonic():
        raise TimeoutError(expired)
    revoked = Event()
    worker_claim = OrdinaryCaptureWorkerClaim(
        lease=lease, worker_ticket_id=worker_ticket_id,
        canonical_claim=_claim_projection(canonical_claim),
        existing_deadline=deadline, _revoked=revoked,
    )

    def owned_executor(stage_context):
        if revoked.is_set() or not live_capture_lease(lease) or time.monotonic() >= deadline:
            raise TimeoutError(expired)
        token = _ACTIVE_CLAIM.set(worker_claim)
        try:
            result = executor(stage_context)
            if current_ordinary_capture_claim() is not worker_claim:
                raise TimeoutError(expired)
            return result
        finally:
            _ACTIVE_CLAIM.reset(token)

    try:
        return execute_stage(owned_executor, context, stage_id=STAGE, timeout_seconds=timeout_seconds)
    finally:
        # The timeout wrapper may return before the daemon thread exits.
        revoked.set()
