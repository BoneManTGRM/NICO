"""Compare proposed Spanish proof admission fields without granting authority."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

_REPOSITORY = "BoneManTGRM/NICO"
_REPOSITORY_URL = f"https://github.com/{_REPOSITORY}"
_REF = "refs/heads/main"
_WORKFLOW_REF = f"{_REPOSITORY}/.github/workflows/spanish-comprehensive-production-proof.yml@{_REF}"
_ORIGINAL_ID_FORMAT = r"comprun_[0-9a-f]{32}"
_COMMISSION_KIND = "spanish-comprehensive-five-assessments-v1"


@dataclass(frozen=True, slots=True)
class ProposedAdmissionBinding:
    original_assessment_id: str
    producer_workflow_ref: str
    release_sha: str
    producer_run_id: str
    producer_run_attempt: str
    assessed_repository_url: str
    assessed_commit_sha: str
    assessed_tree_sha: str


def _require_fields(record: Mapping[str, object], fields: dict[str, str], error: str) -> None:
    for key, expected in fields.items():
        value = record.get(key)
        if type(value) is not str or value != expected:
            raise ValueError(error)


def validate_proposed_admission_binding(
    proposal: ProposedAdmissionBinding,
    *,
    original_identity: Mapping[str, object],
    producer_session: Mapping[str, object],
    commission: str,
) -> None:
    """Check exact agreement only. Callers must establish input provenance separately.

    The commission covers five assessments and contains no assessment ID. Compare
    the proposed original with a separate canonical run identity. Success says
    nothing about session authenticity, commission approval or observed Git objects.
    """
    if not isinstance(proposal, ProposedAdmissionBinding):
        raise ValueError("invalid_proof_binding")
    if (
        type(proposal.original_assessment_id) is not str
        or not re.fullmatch(_ORIGINAL_ID_FORMAT, proposal.original_assessment_id)
    ):
        raise ValueError("invalid_proof_assessment")
    if (
        type(proposal.assessed_repository_url) is not str
        or proposal.assessed_repository_url != _REPOSITORY_URL
        or type(proposal.producer_workflow_ref) is not str
        or proposal.producer_workflow_ref != _WORKFLOW_REF
    ):
        raise ValueError("invalid_proof_scope")
    for oid in (proposal.release_sha, proposal.assessed_commit_sha, proposal.assessed_tree_sha):
        if type(oid) is not str or not re.fullmatch(r"[0-9a-f]{40}", oid) or oid == "0" * 40:
            raise ValueError("invalid_proof_git_identity")
    for number in (proposal.producer_run_id, proposal.producer_run_attempt):
        if type(number) is not str or not re.fullmatch(r"[1-9][0-9]{0,19}", number):
            raise ValueError("invalid_proof_producer_identity")

    if not isinstance(original_identity, Mapping):
        raise ValueError("invalid_proof_assessment")
    repository = original_identity.get("repository")
    if type(repository) is not str or repository not in (_REPOSITORY, _REPOSITORY_URL):
        raise ValueError("invalid_proof_assessment")
    _require_fields(
        original_identity,
        {
            "customer_id": "nico_production_proof",
            "project_id": "spanish_comprehensive_production",
            "run_id": proposal.original_assessment_id,
            "commit_sha": proposal.assessed_commit_sha,
        },
        "invalid_proof_assessment",
    )

    if not isinstance(producer_session, Mapping):
        raise ValueError("invalid_proof_producer_session")
    _require_fields(
        producer_session,
        {
            "authority": "github_actions_production_proof",
            "scope": "nico_production_proof",
            "proof_role": "producer",
            "repository": _REPOSITORY,
            "ref": _REF,
            "workflow_ref": proposal.producer_workflow_ref,
            "sha": proposal.release_sha,
            "run_id": proposal.producer_run_id,
            "run_attempt": proposal.producer_run_attempt,
        },
        "invalid_proof_producer_session",
    )

    expected_commission = "|".join(
        (
            _COMMISSION_KIND,
            proposal.release_sha,
            proposal.assessed_repository_url,
            proposal.assessed_commit_sha,
            proposal.assessed_tree_sha,
            proposal.producer_run_id,
            proposal.producer_run_attempt,
        )
    )
    if type(commission) is not str or commission != expected_commission:
        raise ValueError("invalid_proof_commission")


# Reserved for independent source review of the Spanish-proof owner authority.
# A request, environment variable or GitHub producer session cannot select it.
_SPANISH_COMMISSION_PUBLIC_KEY: bytes | None = None


def _owner_decision_bytes(
    proposal: ProposedAdmissionBinding,
    *,
    original_identity: Mapping[str, object],
    producer_session: Mapping[str, object],
    commission: str,
    original_assessment_ids: tuple[str, ...],
) -> bytes:
    validate_proposed_admission_binding(
        proposal,
        original_identity=original_identity,
        producer_session=producer_session,
        commission=commission,
    )
    if type(original_assessment_ids) is not tuple or len(original_assessment_ids) != 5:
        raise ValueError("invalid_proof_originals")
    for assessment_id in original_assessment_ids:
        if type(assessment_id) is not str or not re.fullmatch(_ORIGINAL_ID_FORMAT, assessment_id):
            raise ValueError("invalid_proof_originals")
    if (
        len(set(original_assessment_ids)) != 5
        or proposal.original_assessment_id not in original_assessment_ids
    ):
        raise ValueError("invalid_proof_originals")

    # All variable fields above have exact ASCII formats that exclude newlines.
    lines = (
        "nico.spanish-production-proof.owner-admission.v1",
        proposal.producer_workflow_ref,
        commission,
        *sorted(original_assessment_ids),
    )
    return ("\n".join(lines) + "\n").encode("ascii")


def verify_owner_commission_for_original(
    proposal: ProposedAdmissionBinding,
    *,
    original_identity: Mapping[str, object],
    producer_session: Mapping[str, object],
    commission: str,
    original_assessment_ids: tuple[str, ...],
    signature: bytes | None,
) -> None:
    """Verify the detached decision for this original in one five-assessment batch.

    The caller must independently authenticate the current producer and supply
    the reserved identity. This check does not reserve or consume an assessment.
    """
    if type(signature) is not bytes or len(signature) != 64:
        raise ValueError("invalid_owner_commission_signature")
    key = _SPANISH_COMMISSION_PUBLIC_KEY
    if type(key) is not bytes or len(key) != 32:
        raise ValueError("owner_commission_authority_unavailable")

    message = _owner_decision_bytes(
        proposal,
        original_identity=original_identity,
        producer_session=producer_session,
        commission=commission,
        original_assessment_ids=original_assessment_ids,
    )
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, message)
    except (InvalidSignature, ValueError):
        raise ValueError("invalid_owner_commission_signature") from None
