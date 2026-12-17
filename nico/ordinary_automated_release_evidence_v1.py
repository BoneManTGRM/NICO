"""Default-off Ordinary release evidence gate. No I/O or release authority.

A deployment adapter is intentionally absent. A trusted host would need to
authenticate the approved policy and fetch live evidence outside PR control;
do not construct that adapter from PR files or caller-provided receipts.
"""
from dataclasses import dataclass
from enum import Enum
from re import fullmatch
from time import time
from typing import Callable

REPOSITORY = "BoneManTGRM/NICO"
MAX_AGE_SECONDS = 60
CONTEXT = "NICO Ordinary / automated release evidence"


class Verdict(str, Enum):
    HOLD = "hold"
    EVIDENCE_READY = "evidence_ready"  # Not approval, merge, or release.


@dataclass(frozen=True)
class Identity:
    repository: str
    base: str
    head: str
    merge: str
    tree: str
    workflow_manifest: str


@dataclass(frozen=True)
class Result:
    context: str
    app_id: int
    conclusion: str
    run_id: int
    attempt: int
    job_id: int


@dataclass(frozen=True)
class Policy:
    identity: Identity
    approved_until: int
    required: tuple[tuple[str, int], ...]
    ordinary_routes: frozenset[str]
    protected_routes: frozenset[str]
    # These reflect authenticated, independent authorization of this exact
    # policy, not an inference from a passing check or a toggle.
    authorization_verified: bool
    unchanged_existing_requirements_verified: bool


@dataclass(frozen=True)
class Evidence:
    identity: Identity
    observed_at: int
    selected_routes: frozenset[str]
    selection_complete: bool
    protected_controls_preserved: bool
    results: tuple[Result, ...]
    # Current attempts must be fetched separately from the submitted results.
    current_attempts: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Binding:
    read_approved_policy: Callable[[], Policy]
    read_live_evidence: Callable[[], Evidence]


@dataclass(frozen=True)
class Decision:
    outcome: Verdict
    reason: str


def _hold(reason: str) -> Decision:
    return Decision(Verdict.HOLD, reason)


def _valid_identity(identity: Identity) -> bool:
    return (
        identity.repository == REPOSITORY
        and all(fullmatch("[0-9a-f]{40}", x) for x in
                (identity.base, identity.head, identity.merge, identity.tree))
        and bool(fullmatch("[0-9a-f]{64}", identity.workflow_manifest))
    )


def _positive(value: int) -> bool:
    return type(value) is int and value > 0


def _readback_complete(e: Evidence, p: Policy, now: int) -> str | None:
    if e.identity != p.identity or not 0 <= now - e.observed_at <= MAX_AGE_SECONDS:
        return "identity_or_freshness"
    if e.selection_complete is not True or e.protected_controls_preserved is not True:
        return "selection_or_protection_unverified"
    if e.selected_routes != p.ordinary_routes or e.selected_routes & p.protected_routes:
        return "nonordinary_or_protected_route"
    expected = dict(p.required)
    if (not expected or len(expected) != len(p.required)
            or any(not k or not _positive(v) for k, v in p.required)):
        return "invalid_required_checks"
    attempts = dict(e.current_attempts)
    if len(attempts) != len(e.current_attempts):
        return "ambiguous_current_attempt"
    if any(not _positive(k) or not _positive(v) for k, v in e.current_attempts):
        return "invalid_current_attempt"
    names, jobs = set(), set()
    for r in e.results:
        if (r.context in names or r.job_id in jobs or r.context not in expected
                or not all(_positive(x) for x in (r.run_id, r.attempt, r.job_id, r.app_id))
                or r.app_id != expected[r.context] or r.conclusion != "success"
                or attempts.get(r.run_id) != r.attempt):
            return "check_not_current_unique_success"
        names.add(r.context)
        jobs.add(r.job_id)
    return None if names == set(expected) else "required_check_missing"


def evaluate(binding: Binding | None = None, *, enabled: bool = False) -> Decision:
    """Evaluate only; never publish. Even ready evidence must be revalidated
    at the authoritative release decision. This function does not lock refs.
    """
    if enabled is not True or binding is None:
        return _hold("disabled_or_unbound")
    try:
        p = binding.read_approved_policy()
        now = int(time())
        if (p.authorization_verified is not True
                or p.unchanged_existing_requirements_verified is not True
                or p.approved_until <= now or not _valid_identity(p.identity)
                or not p.ordinary_routes or not p.protected_routes
                or p.ordinary_routes & p.protected_routes):
            return _hold("unapproved_or_invalid_policy")
        first = binding.read_live_evidence()
        reason = _readback_complete(first, p, int(time()))
        if reason:
            return _hold(reason)
        second = binding.read_live_evidence()
        now = int(time())
        reason = _readback_complete(second, p, now)
        if reason:
            return _hold(reason)
        current_policy = binding.read_approved_policy()
        now = int(time())
        if (first.results != second.results
                or first.current_attempts != second.current_attempts
                or second.observed_at < first.observed_at
                or not 0 <= now - second.observed_at <= MAX_AGE_SECONDS
                or p.approved_until <= now or current_policy != p):
            return _hold("evidence_or_policy_changed")
        return Decision(Verdict.EVIDENCE_READY, "exact_evidence_complete")
    except Exception:
        return _hold("trusted_readback_unavailable")
