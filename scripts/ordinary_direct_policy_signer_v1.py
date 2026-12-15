"""Private release-operator signer for only the Ordinary direct policy.

No routes, key handling, configuration loading, or automatic enrollment.
The operator must supply an independently authenticated exact approval and an
existing restricted signing callback; neither is derived from the declaration.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
import re

from nico import ordinary_direct_policy_v1 as policy
from scripts import ordinary_reviewer_sessions_v1 as sessions


@dataclass(frozen=True, slots=True, repr=False)
class ExactPolicyApproval:
    """Detached release-owner authorization, authenticated by the operator."""

    authority: str
    verification_key: bytes
    document_sha256: str
    repository: str
    commit_sha: str
    snapshot_tree_sha: str
    review_expires_at: datetime
    approval_expires_at: datetime


@dataclass(frozen=True, slots=True, repr=False)
class _Separation:
    owner: str
    reviewer: str
    session_issuer: str
    owner_key: bytes
    reviewer_key: bytes
    issuer_key: bytes


def _require(condition):
    if not condition:
        raise PermissionError("direct_policy_issuance_denied")


def _deadline(value):
    return type(value) is datetime and value.utcoffset() is not None


def _key(value):
    return type(value) is bytes and len(value) == 32 and any(value)


def _release_separation(release, authority, verification_key):
    _require(type(release) is sessions.Release)
    _require(type(release.owner) is sessions.Member and type(release.reviewer) is sessions.Member)
    principals = (release.owner.principal, release.reviewer.principal, release.issuer)
    keys = (release.owner.verification_key, release.reviewer.verification_key, release.issuer_key)
    _require(all(isinstance(p, str) and p for p in principals)
             and len(set(principals)) == 3 and all(_key(k) for k in keys) and len(set(keys)) == 3)
    _require(type(authority) is str and re.fullmatch(r"github:[1-9][0-9]*", authority)
             and authority not in (*principals, release.owner.authority, release.reviewer.authority,
                                            f"github:{release.owner.github_id}",
                                            f"github:{release.reviewer.github_id}")
             and _key(verification_key) and verification_key not in keys)
    return _Separation(*principals, *keys)


def _check(document, approval, release):
    _require(type(approval) is ExactPolicyApproval)
    pins = _release_separation(release, approval.authority, approval.verification_key)
    _require(type(approval.repository) is str and approval.repository.lower() == "bonemantgrm/nico"
             and all(type(v) is str and re.fullmatch(r"[0-9a-f]{40}", v) and v.strip("0")
                     for v in (approval.commit_sha, approval.snapshot_tree_sha))
             and _deadline(approval.review_expires_at) and _deadline(approval.approval_expires_at)
             and datetime.now(UTC) < min(approval.review_expires_at, approval.approval_expires_at))
    _require(type(document) is bytes and 0 < len(document) <= 64 * 1024
             and type(approval.document_sha256) is str
             and compare_digest(sha256(document).hexdigest(), approval.document_sha256))
    _, rules = policy._declaration(document, approval.document_sha256, approval.authority,
                                  approval.repository, approval.commit_sha, approval.snapshot_tree_sha,
                                  approval.review_expires_at)
    return pins, len(rules)


def preflight(document: bytes, *, approval: ExactPolicyApproval, release: sessions.Release) -> int:
    """Validate the exact approved bytes without invoking any signing authority."""
    try:
        return _check(document, approval, release)[1]
    except Exception:
        raise PermissionError("direct_policy_preflight_denied") from None


def issue(document: bytes, *, approval: ExactPolicyApproval, release: sessions.Release,
          sign: Callable[[bytes], bytes]) -> policy.SignedPolicy:
    """Produce a detached envelope for operator readback, not for installation."""
    try:
        pins, _ = _check(document, approval, release)
        # Do not repurpose the host's standing signer, even if it is callable.
        _require(callable(sign) and sign is not release.sign)
        signature = sign(policy._message(document))
        _require(datetime.now(UTC) < approval.approval_expires_at)
        envelope = policy.SignedPolicy(approval.authority, approval.verification_key,
                                       approval.document_sha256, document, signature)
        # Same verifier used by the authorized reviewer, including expiry and
        # post-signature parsing. Nothing is returned if the key or bytes differ.
        policy.inventory(envelope, pins, approval, approval.review_expires_at)
        return envelope
    except Exception:
        raise PermissionError("direct_policy_issuance_denied") from None


def verify_for_release(envelope: policy.SignedPolicy, *, approval: ExactPolicyApproval,
                       release: sessions.Release) -> int:
    """Readback against the separately authenticated approval; never re-sign."""
    try:
        _require(type(envelope) is policy.SignedPolicy
                 and envelope.authority == approval.authority
                 and envelope.verification_key == approval.verification_key
                 and envelope.document_sha256 == approval.document_sha256)
        pins, count = _check(envelope.document, approval, release)
        policy.inventory(envelope, pins, approval, approval.review_expires_at)
        return count
    except Exception:
        raise PermissionError("direct_policy_release_readback_denied") from None
