"""Authenticate a separately commissioned Ordinary job route.

Only the protected host supplies signing-key, live contract and route
readers. This module does not provision trust or authorize any run.
"""
from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from time import time

from .ordinary_automated_release_policy_v1 import (
    ProtectedContract, TrustedKey, _pairs, _reject_constant, _sha256,
)
from .ordinary_automated_release_evidence_v1 import _valid_identity
from .ordinary_automated_release_review_v1 import RouteReadback

_DOMAIN = b"NICO Ordinary job route commission v1\0"
_PURPOSE = "ordinary_job_route_readonly_v1"
_MAX_BYTES = 65536
_MAX_VALIDITY = 900


def _canonical(value) -> bytes:
    return json.dumps(value, allow_nan=False, ensure_ascii=True,
                      separators=(",", ":"), sort_keys=True).encode("ascii")


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("ordinary_route_commission_unverified")


def _commission_payload(
    contract: ProtectedContract,
    route: RouteReadback,
    issued: int,
    expires: int,
) -> dict:
    _require(_valid_identity(contract.identity) and route.identity == contract.identity
             and _sha256(contract.enforcement_record_sha256)
             and route.selection_complete is True and route.protected_controls_preserved is True
             and route.selected_routes == contract.ordinary_routes
             and not route.selected_routes & contract.protected_routes
             and route.check_subject_sha in (route.identity.head, route.identity.merge)
             and type(route.repository_id) is int and route.repository_id > 0
             and 0 < len(route.authorized_jobs) <= 100)
    jobs = sorted(route.authorized_jobs, key=lambda j: j.context)
    _require(len({j.context for j in jobs}) == len(jobs)
             and tuple(sorted((j.context, j.app_id) for j in jobs)) == tuple(sorted(contract.required))
             and all(all(type(n) is int and n > 0 for n in
                         (j.app_id, j.workflow_id, j.run_id, j.expected_attempt))
                     and type(j.job_name) is str and bool(j.job_name) and bool(j.context)
                     and j.event in {"pull_request", "push"} for j in jobs))
    return {
        "purpose": _PURPOSE, "issued_at": issued, "expires_at": expires,
        "identity": asdict(route.identity),
        "enforcement_record_sha256": contract.enforcement_record_sha256,
        "repository_id": route.repository_id, "check_subject_sha": route.check_subject_sha,
        "selected_routes": sorted(route.selected_routes),
        "authorized_jobs": [asdict(j) for j in jobs],
    }


@dataclass(frozen=True, slots=True)
class UnsignedRouteCommission:
    commission_bytes: bytes
    signing_bytes: bytes
    signing_sha256: str


def prepare_unsigned_route_commission(
    *,
    read_enforced_contract: Callable[[], ProtectedContract],
    read_current_route: Callable[[], RouteReadback],
    issued_at: int,
    expires_at: int,
) -> UnsignedRouteCommission:
    """Prepare signing bytes, never authorize jobs or mint a signature.

    Only the protected host can supply authenticated live observations.
    This handoff does not enable the reviewer and has no signing credentials.
    """
    _require(type(issued_at) is int and type(expires_at) is int
             and 0 < issued_at <= int(time()) < expires_at
             and 0 < expires_at - issued_at <= _MAX_VALIDITY)
    contract, route = read_enforced_contract(), read_current_route()
    raw = _canonical(_commission_payload(contract, route, issued_at, expires_at))
    _require(0 < len(raw) <= _MAX_BYTES)

    # Catch conflicting attempts or two check contexts claiming one job
    # before asking a signer. The protected reader still checks live jobs.
    run_pins: dict[int, tuple[int, int, str]] = {}
    job_ids: set[tuple[int, str]] = set()
    for job in route.authorized_jobs:
        pin = (job.workflow_id, job.expected_attempt, job.event)
        identity = (job.run_id, job.job_name)
        _require(run_pins.setdefault(job.run_id, pin) == pin and identity not in job_ids)
        job_ids.add(identity)
    _require(read_enforced_contract() == contract and read_current_route() == route
             and issued_at <= int(time()) < expires_at)
    signing = _DOMAIN + raw
    return UnsignedRouteCommission(raw, signing, sha256(signing).hexdigest())


def commissioned_route_reader(
    *,
    read_signed_commission: Callable[[], tuple[bytes, str, bytes]],
    read_route_key: Callable[[str], TrustedKey],
    read_enforced_contract: Callable[[], ProtectedContract],
    read_current_route: Callable[[], RouteReadback],
) -> Callable[[], RouteReadback]:
    """Authenticate route commission against trusted current GitHub readbacks.

    The host must scope this key lookup to route authorities, separate from
    policy, custody and PR credentials. Nothing trusts caller-supplied JSON
    as live evidence. Readbacks must already be independently authenticated.
    """
    def read() -> RouteReadback:
        raw, key_id, signature = read_signed_commission()
        _require(type(raw) is bytes and 0 < len(raw) <= _MAX_BYTES
                 and _sha256(key_id) and type(signature) is bytes and len(signature) == 64)
        key = read_route_key(key_id)
        _require(key.enabled is True and type(key.public_key) is bytes
                 and len(key.public_key) == 32 and sha256(key.public_key).hexdigest() == key_id)
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(key.public_key).verify(signature, _DOMAIN + raw)
        data = json.loads(raw.decode("ascii"), object_pairs_hook=_pairs, parse_constant=_reject_constant)
        _require(type(data) is dict and set(data) == {
            "purpose", "issued_at", "expires_at", "identity", "enforcement_record_sha256",
            "repository_id", "check_subject_sha", "selected_routes", "authorized_jobs",
        } and _canonical(data) == raw and data["purpose"] == _PURPOSE)
        issued, expires = data["issued_at"], data["expires_at"]
        _require(type(issued) is int and type(expires) is int
                 and 0 < key.valid_from <= issued <= int(time()) < expires <= key.valid_until
                 and 0 < expires - issued <= _MAX_VALIDITY)
        contract, route = read_enforced_contract(), read_current_route()
        expected = _commission_payload(contract, route, issued, expires)
        _require(_canonical(expected) == raw and read_enforced_contract() == contract
                 and read_current_route() == route and read_route_key(key_id) == key
                 and read_signed_commission() == (raw, key_id, signature)
                 and issued <= int(time()) < expires)
        return route
    return read
