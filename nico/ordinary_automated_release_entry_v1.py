"""Evidence-only entry point for the protected Ordinary review host.

The host, not the candidate, must install the four independent authority
readers and supply a NICO-scoped GitHub read token. This module does not
load environment variables, boot a trust root, publish checks, or approve
anything. Do not expose it as a request handler.
"""
from collections.abc import Callable
from dataclasses import dataclass

from .ordinary_automated_release_commission_v1 import commissioned_route_reader
from .ordinary_automated_release_evidence_v1 import Decision, evaluate
from .ordinary_automated_release_policy_v1 import (
    ProtectedContract, TrustedKey, approved_policy_reader,
)
from .ordinary_automated_release_review_v1 import RouteReadback, review_ordinary
from .ordinary_automated_release_transport_v1 import make_review_github_get


@dataclass(frozen=True, slots=True)
class ProtectedReviewAuthority:
    read_signed_record: Callable[[], tuple[bytes, str, bytes]]
    read_policy_key: Callable[[str], TrustedKey]
    read_enforced_contract: Callable[[], ProtectedContract]
    read_authoritative_route: Callable[[], RouteReadback]
    read_github_token: Callable[[], str]


def read_protected_review(
    authority: ProtectedReviewAuthority | None = None,
    *,
    enabled: bool = False,
) -> Decision:
    """Return a private evidence verdict, never human sign-off."""
    if enabled is not True or type(authority) is not ProtectedReviewAuthority:
        return evaluate()
    read_policy = approved_policy_reader(
        read_signed_record=authority.read_signed_record,
        read_policy_key=authority.read_policy_key,
        read_enforced_contract=authority.read_enforced_contract,
    )

    # The verifier validates policy and route before requesting its first
    # job. Initialize exactly one shared network budget on that first GET,
    # so disabled or rejected runs need not read a GitHub secret.
    get_json: Callable[[str], dict] | None = None

    def read_github(path: str) -> dict:
        nonlocal get_json
        if get_json is None:
            get_json = make_review_github_get(authority.read_github_token())
        return get_json(path)

    return review_ordinary(
        enabled=True,
        read_approved_policy=read_policy,
        read_authoritative_route=authority.read_authoritative_route,
        github_get_object=read_github,
    )


@dataclass(frozen=True, slots=True)
class CommissionedReviewAuthority:
    """Inputs supplied by the installed, protected host, never by the PR."""

    read_signed_policy: Callable[[], tuple[bytes, str, bytes]]
    read_policy_key: Callable[[str], TrustedKey]
    read_enforced_contract: Callable[[], ProtectedContract]
    read_signed_commission: Callable[[], tuple[bytes, str, bytes]]
    read_route_key: Callable[[str], TrustedKey]
    read_current_route: Callable[[], RouteReadback]
    read_github_token: Callable[[], str]


def read_commissioned_review(
    authority: CommissionedReviewAuthority | None = None,
    *,
    enabled: bool = False,
) -> Decision:
    """Verify signed routes end to end; return evidence only, not approval."""
    if enabled is not True or type(authority) is not CommissionedReviewAuthority:
        return evaluate()

    # A live route observation alone must never authorize jobs through this
    # entry point. Every snapshot uses the commissioned reader with the same
    # protected contract source used to authenticate policy.
    read_authoritative_route = commissioned_route_reader(
        read_signed_commission=authority.read_signed_commission,
        read_route_key=authority.read_route_key,
        read_enforced_contract=authority.read_enforced_contract,
        read_current_route=authority.read_current_route,
    )
    return read_protected_review(
        ProtectedReviewAuthority(
            read_signed_record=authority.read_signed_policy,
            read_policy_key=authority.read_policy_key,
            read_enforced_contract=authority.read_enforced_contract,
            read_authoritative_route=read_authoritative_route,
            read_github_token=authority.read_github_token,
        ),
        enabled=True,
    )
