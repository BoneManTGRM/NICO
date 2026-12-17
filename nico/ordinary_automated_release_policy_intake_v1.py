"""Prepare signing bytes for an independently authorized Ordinary policy.

This is an offline, unsigned handoff step. It neither discovers trust, signs,
enables the reviewer, nor authorizes a job. Only a protected host may supply
the independently authenticated contract and route readers; never load them
from a candidate checkout or accept PR-supplied records in their place.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from time import time
from typing import Callable

from .ordinary_automated_release_evidence_v1 import _valid_identity
from .ordinary_automated_release_policy_v1 import (
    _DOMAIN, _MAX_BYTES, _MAX_VALIDITY, _PURPOSE, _sha256, ProtectedContract,
)
from .ordinary_automated_release_review_v1 import RouteReadback


@dataclass(frozen=True)
class UnsignedOrdinaryPolicy:
    policy_bytes: bytes
    signing_bytes: bytes
    signing_sha256: str
    # Review metadata only; the signed policy does not replace the separately\n    # authenticated route that authorizes these attempts.\n    reviewed_run_attempts: tuple[tuple[int, int], ...]


def prepare_unsigned_policy(
    *,
    read_protected_contract: Callable[[], ProtectedContract],
    read_authoritative_route: Callable[[], RouteReadback],
    issued_at: int,
    expires_at: int,
) -> UnsignedOrdinaryPolicy:
    """Build exact bytes for an authorized signer, or raise (no draft)."""
    now = int(time())
    if (type(issued_at) is not int or type(expires_at) is not int
            or not 0 < issued_at <= now < expires_at
            or expires_at - issued_at > _MAX_VALIDITY):
        raise ValueError("invalid_policy_window")

    contract = read_protected_contract()
    route = read_authoritative_route()
    required = sorted(contract.required)

    def nonempty_label(s: object) -> bool:
        return type(s) is str and 0 < len(s) <= 256

    def positive(n: object) -> bool:
        return type(n) is int and n > 0

    if (not _valid_identity(contract.identity)
            or not _sha256(contract.enforcement_record_sha256)
            or route.identity != contract.identity
            or not positive(route.repository_id)
            or route.check_subject_sha not in (route.identity.head, route.identity.merge)
            or route.selection_complete is not True
            or route.protected_controls_preserved is not True
            or not contract.ordinary_routes or not contract.protected_routes
            or route.selected_routes != contract.ordinary_routes
            or route.selected_routes & contract.protected_routes
            or not all(nonempty_label(r) for r in contract.ordinary_routes | contract.protected_routes)
            or not required
            or any(not nonempty_label(k) or not positive(app_id) for k, app_id in required)
            or len({k for k, _ in required}) != len(required)
            or sorted((j.context, j.app_id) for j in route.authorized_jobs) != required):
        raise ValueError("unverified_policy_scope")

    runs: dict[int, tuple[int, int, str]] = {}
    identities: set[tuple[int, str]] = set()
    for job in route.authorized_jobs:
        if (not all(positive(v) for v in (job.app_id, job.workflow_id, job.run_id, job.expected_attempt))
                or not nonempty_label(job.job_name)
                or job.event not in {"pull_request", "push"}):
            raise ValueError("invalid_authorized_job")
        pin = (job.workflow_id, job.expected_attempt, job.event)
        identity = (job.run_id, job.job_name)
        if runs.get(job.run_id, pin) != pin or identity in identities:
            raise ValueError("ambiguous_authorized_attempt")
        runs[job.run_id] = pin
        identities.add(identity)

    raw = json.dumps({
        "purpose": _PURPOSE,
        "identity": asdict(contract.identity),
        "issued_at": issued_at,
        "expires_at": expires_at,
        "required": required,
        "ordinary_routes": sorted(contract.ordinary_routes),
        "protected_routes": sorted(contract.protected_routes),
        "enforcement_record_sha256": contract.enforcement_record_sha256,
    }, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")

    if not 0 < len(raw) <= _MAX_BYTES:
        raise ValueError("policy_payload_out_of_bounds")
    if (read_protected_contract() != contract
            or read_authoritative_route() != route
            or int(time()) >= expires_at):
        raise ValueError("policy_scope_changed")
    signing = _DOMAIN + raw
    return UnsignedOrdinaryPolicy(
        policy_bytes=raw,
        signing_bytes=signing,
        signing_sha256=sha256(signing).hexdigest(),
        reviewed_run_attempts=tuple(sorted((run_id, pin[1]) for run_id, pin in runs.items())),
    )
