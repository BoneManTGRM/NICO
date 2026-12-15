"""Private custody boundary for study acceptance and exact run authorization."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
import secrets
from time import monotonic
from typing import Protocol

from nico import ordinary_architecture_approval as approval

STUDY = "nico.private-architecture-study.v1"
RUN = "nico.architecture-run-authorization.v1"


@dataclass(frozen=True, slots=True, repr=False)
class Attestation:
    """Authenticated role and immutable person ID from custody, outside the body."""

    name: str
    role: str
    principal: str
    head: str
    recorded_at: datetime
    independent_of_producers: bool
    digest: str
    body: bytes


@dataclass(frozen=True, slots=True, repr=False)
class Delivery:
    """One private output. Never expose the whole batch to any recipient."""

    role: str
    principal: str
    body: bytes


@dataclass(frozen=True, slots=True, repr=False)
class RunAuthorization:
    """One live lookup of an accepted study and an authorized protected run."""

    acceptance: str
    run: str
    nonce: bytes
    checked_at: datetime
    expires_at: datetime


class Authority(Protocol):
    """Fail closed on withdrawal, expiry or loss of custody.

    Read only authenticated originals authorized for this study and phase.
    Never derive a principal, digest or timestamp from the body. NICO must
    atomically compare the head and live grant (including both sessions),
    consume it once and store the private output for its audience. Re-read
    permissions and each recipient's standing under the host's revocation
    lock. Reject expired decisions and never redistribute a batch. A failed
    or interrupted prediction claim may never be reset or replayed.
    """

    def batch(self, documents): ...

    def complete_batch(self) -> bool: ...

    def read(self, *, head: str, role: str, name: str, standing: object,
             scope_sha256: str, purpose: str) -> Attestation | None: ...

    def current_participants(self, transaction, *, root: str, scope_sha256: str) -> dict[str, str]:
        """Current authorized, independent people by role under the revocation lock."""
        ...

    def authorized_run(self, *, acceptance: str, run: str, nonce: bytes, report=None) -> RunAuthorization | None:
        """Read the live acceptance and exact grant. Never echo a nonce on cached state."""
        ...


# No request, assessed repository, command, packet or environment override.
_AUTHORITY: Authority | None = None


def _commitment(data: dict) -> str:
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def study_scope(root, previous, phase):
    purpose = STUDY + "." + phase
    return purpose, _commitment([root, previous, purpose])


def run_commitment(accepted, identity, ledger_id, receipt_sha256, scope_sha256):
    """Identical digest for private advance signing and fresh protected capture."""
    return RUN, _commitment({
        "version": RUN, "acceptance": accepted, "identity": identity, "ledger": ledger_id,
        "receipt": receipt_sha256, "scope": scope_sha256,
    })


def run_scope(release, receipt, ledger_id):
    """Exact signing coordinates, never an authorization by themselves."""
    return run_commitment(acceptance(release), receipt["identity"], ledger_id,
                          receipt["digest"], receipt["facts"]["scope_sha256"])


def acceptance(release: approval.PolicyRelease) -> str:
    """Join the authenticated study to the independently pinned release bytes."""
    auth = release.authentication
    return _commitment({
        "version": "nico.architecture-study-acceptance.v1", "control": "architecture_debt",
        "study": auth.study_sha256, "support": auth.evidence_sha256,
        "author": auth.author, "reviewers": auth.reviewers,
        "adjudicator": auth.adjudicator, "approver": auth.approved_by,
        "rubric": auth.rubric_sha256, "calibration": auth.calibration_sha256,
        "holdout": auth.holdout_result_sha256, "approval": auth.approval_sha256,
    })


def origin_status(evidence: dict) -> str:
    """Eligibility after the existing v4 projector has rejoined the protected sites.

    An ungraded export must remain usable to obtain the missing origin evidence.
    Never promote an uncertain import to an external edge or a runtime claim.
    """
    try:
        imports = evidence["receipt"]["facts"]["imports"]
        for row in evidence["import_classifications"]:
            # Only absolute Python bases invoke external search. Local package
            # edges have already been witnessed by the protected projection.
            if not row["base"] or row["base"].startswith(".") or row["classification"] == "verified_internal":
                continue
            if imports["origin_sha256"] is None:
                return "architecture_import_scope_missing"
            if row["classification"] == "verified_external":
                if not row["external_evidence"]:
                    return "architecture_import_clearance_missing"
                continue
            if row["reason"] in ("possible_local_shadow", "ambiguous_root", "ambiguous_roots"):
                return "architecture_import_shadow_unresolved"
            if row["reason"] != "dynamic_import_in_source":
                return "architecture_import_origin_unverified"
            # Keep dynamic uncertainty in the input for the frozen evaluator.
        return "verified"
    except (AttributeError, KeyError, TypeError):
        return "architecture_import_projection_unavailable"


def decision_status(release, receipt, ledger_id, *, report=None) -> str:
    """Private diagnostics after package and protected receipt validation."""
    from nico import ordinary_architecture_evaluator_v1 as development
    from nico import ordinary_architecture_custody_v1 as intake

    authority = _AUTHORITY
    if release is None or release is not approval._RELEASE:
        return "architecture_release_not_installed"
    if release.evaluate is development.evaluate:
        return "architecture_bounded_static_evidence_only"
    if type(release.authentication) is not approval.IntakeAuthentication:
        return "architecture_study_authentication_missing"
    if type(authority) is not intake._Authority:
        return "architecture_decision_authority_missing"
    try:
        accepted = acceptance(release)
        _, run = run_scope(release, receipt, ledger_id)
        nonce = secrets.token_bytes(32)
        started = monotonic()
        requested = datetime.now(UTC)
        grant = authority.authorized_run(acceptance=accepted, run=run, nonce=nonce, report=report)
        now = datetime.now(UTC)
        if type(grant) is not RunAuthorization:
            return "architecture_exact_run_grant_missing"
        if (grant.acceptance != accepted or grant.run != run or type(grant.nonce) is not bytes
                or not secrets.compare_digest(grant.nonce, nonce)):
            return "architecture_run_grant_mismatch"
        if (type(grant.checked_at) is not datetime or type(grant.expires_at) is not datetime
                or grant.checked_at.tzinfo is not UTC or grant.expires_at.tzinfo is not UTC
                or not requested <= grant.checked_at <= now < grant.expires_at
                or not 0 <= monotonic() - started < 15):
            return "architecture_run_grant_stale"
        if authority is not _AUTHORITY or release is not approval._RELEASE:
            return "architecture_authority_changed"
        return "authorized"
    except Exception:
        return "architecture_decision_authority_unavailable"


def current_decision(release, receipt, ledger_id, *, report=None) -> bool:
    return decision_status(release, receipt, ledger_id, report=report) == "authorized"
