"""Admission interface for separately commissioned NICO TypeScript build inputs.

This module does not authenticate a workflow or start one. Commission must be
constructed by protected orchestration from independently verified provenance;
never deserialize it from the package or derive its pins from submitted bytes.
"""
from dataclasses import dataclass
from hmac import compare_digest
import re
from hashlib import sha256

from nico.nico_ci_typescript_typegen_inputs_v1 import MAX_ARCHIVE, TrustedTypegenPin
from nico.nico_typescript_confined_bridge_v1 import (
    AssessedIdentity, OwnedTypeScriptPolicy, TrustedCompiler, run_owned_native_bridge,
)

REPOSITORY = "BoneManTGRM/NICO"
REPOSITORY_ID = 1282576027
COMMIT = "faaa10b037eb58e4175561b96dadf0d929764df4"
TREE = "2b34a0dcd034e872c21142b4c742b63e80c08714"


@dataclass(frozen=True)
class Commission:
    producer_commit: str
    producer_run_id: str
    producer_attempt: str
    assessment_id: str
    scan_id: str
    next_version: str
    source_inventory_sha256: str
    verified_producer_receipt_sha256: str
    generated_hashes: tuple[tuple[str, str], ...]
    archive_sha256: str
    mount_digests: tuple[tuple[str, str], ...]
    runtime: TrustedCompiler


def observe(*, commission: Commission | None, repository_id, assessed,
            accepted_source, verified_checkout_source, assessment_id, scan_id,
            source_inventory, source_mount, generated_archive,
            dependency_mount, compiler_lib_mount):
    """Call only after accepted scan acquisition; never replace missing pins."""
    unavailable = {"outcome": "unavailable", "reason": "commissioned_typescript_inputs_unverified"}
    try:
        if (not isinstance(commission, Commission)
                or repository_id != REPOSITORY_ID
                or assessed != AssessedIdentity(REPOSITORY, COMMIT, TREE)
                or accepted_source != verified_checkout_source
                or not isinstance(accepted_source, dict)
                or accepted_source.get("repository_id") != REPOSITORY_ID
                or accepted_source.get("commit_sha") != COMMIT
                or accepted_source.get("tree_sha") != TREE
                or not isinstance(assessment_id, str) or not assessment_id
                or not isinstance(scan_id, str) or not scan_id
                or (assessment_id, scan_id) != (commission.assessment_id, commission.scan_id)
                or not re.fullmatch(r"[1-9][0-9]{0,19}", commission.producer_run_id)
                or commission.producer_attempt != "1"
                or commission.next_version != "16.3.5"
                or not isinstance(generated_archive, bytes)
                or len(generated_archive) > MAX_ARCHIVE
                or not compare_digest(sha256(generated_archive).hexdigest(), commission.archive_sha256)):
            return unavailable
        pin = TrustedTypegenPin(
            commission.producer_commit, COMMIT, TREE, commission.source_inventory_sha256,
            commission.verified_producer_receipt_sha256, commission.generated_hashes,
        )
        outcome = run_owned_native_bridge(
            policy=OwnedTypeScriptPolicy(commission.producer_commit, pin, commission.mount_digests),
            verified_producer_commit=commission.producer_commit,
            assessed=assessed, verified_source_inventory=source_inventory, source_mount=source_mount,
            private_generated_bundle=generated_archive, dependency_mount=dependency_mount,
            compiler_lib_mount=compiler_lib_mount, runtime=commission.runtime,
        )
        if outcome.get("outcome") != "compiler_observed":
            return unavailable
        return dict(outcome, producer_commit=commission.producer_commit, target_commit=COMMIT,
                    target_tree=TREE, assessment_id=assessment_id, scan_id=scan_id)
    except (AttributeError, TypeError, ValueError):
        return unavailable
