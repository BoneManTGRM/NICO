"""Composition for Ordinary release evidence, default off.

The three readers must be installed on a trusted release host, outside PR
control. This module must not be loaded from the candidate checkout for a
live decision. No publisher, credentials, or release mutation is provided.
"""
from dataclasses import dataclass
from time import time
from typing import Callable

from .ordinary_automated_release_evidence_v1 import (
    Binding, Decision, Evidence, Identity, Policy, evaluate,
)
from .ordinary_automated_release_github_v1 import JobPin, read_required_jobs


@dataclass(frozen=True)
class RouteReadback:
    identity: Identity
    repository_id: int
    check_subject_sha: str
    selected_routes: frozenset[str]
    selection_complete: bool
    protected_controls_preserved: bool
    authorized_jobs: tuple[JobPin, ...]


def review_ordinary(
    *,
    enabled: bool = False,
    read_approved_policy: Callable[[], Policy] | None = None,
    read_authoritative_route: Callable[[], RouteReadback] | None = None,
    github_get_object: Callable[[str], dict] | None = None,
) -> Decision:
    """Return evidence readiness only; never approve, merge or deploy."""
    if (enabled is not True or read_approved_policy is None
            or read_authoritative_route is None or github_get_object is None):
        return evaluate()

    first_route: RouteReadback | None = None

    def snapshot() -> Evidence:
        nonlocal first_route
        # Age includes the entire read window, not just the final comparison.
        started_at = int(time())
        policy = read_approved_policy()
        route = read_authoritative_route()
        if first_route is not None and first_route != route:
            raise ValueError("Ordinary work selection changed between readbacks")
        first_route = route
        expected_jobs = tuple(sorted(policy.required))
        actual_jobs = tuple(sorted((p.context, p.app_id) for p in route.authorized_jobs))
        if (route.identity != policy.identity
                or route.selection_complete is not True
                or route.protected_controls_preserved is not True
                or route.selected_routes != policy.ordinary_routes
                or route.selected_routes & policy.protected_routes
                or route.check_subject_sha not in (route.identity.head, route.identity.merge)
                or actual_jobs != expected_jobs):
            raise ValueError("Unverified Ordinary work selection")
        results, attempts = read_required_jobs(
            github_get_object,
            repository_id=route.repository_id,
            subject_sha=route.check_subject_sha,
            pins=route.authorized_jobs,
        )
        if read_authoritative_route() != route or read_approved_policy() != policy:
            raise ValueError("Ordinary work selection changed during readback")
        return Evidence(
            identity=route.identity,
            observed_at=started_at,
            selected_routes=route.selected_routes,
            selection_complete=True,
            protected_controls_preserved=True,
            results=results,
            current_attempts=attempts,
        )

    return evaluate(Binding(read_approved_policy, snapshot), enabled=True)
