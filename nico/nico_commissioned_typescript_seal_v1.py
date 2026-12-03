"""Privately seal exact owned NICO declarations after protected provisioning.

This is deliberately not wired to CI. The caller is responsible for authenticating
the reviewed producer receipt and obtaining expected pins independently of the
submitted inputs. It cannot use this function to attest an untrusted build.
"""
from hashlib import sha256
from hmac import compare_digest
import re

from nico.nico_ci_typescript_typegen_inputs_v1 import (
    TrustedTypegenPin,
    admit_private_build_inputs,
    inventory_digest,
    seal_private_build_inputs,
)

REPOSITORY = "BoneManTGRM/NICO"
REPOSITORY_ID = 1282576027
COMMIT = "faaa10b037eb58e4175561b96dadf0d929764df4"
TREE = "2b34a0dcd034e872c21142b4c742b63e80c08714"


def seal_reviewed_inputs(*, trusted_generated_root_fd, expected_pin,
                         verified_workflow_repository, verified_repository_id,
                         verified_producer_commit, verified_run_id, verified_attempt,
                         verified_source_inventory, verified_receipt_sha256,
                         verified_next_version, verified_compiler_version):
    """Return canonical archive bytes, never a completed compiler receipt."""
    if (not isinstance(expected_pin, TrustedTypegenPin)
            or expected_pin.target_commit != COMMIT
            or expected_pin.target_tree != TREE
            or verified_workflow_repository != REPOSITORY
            or verified_repository_id != REPOSITORY_ID
            or verified_producer_commit != expected_pin.producer_commit
            or not isinstance(verified_run_id, str)
            or re.fullmatch(r"[1-9][0-9]{0,19}", verified_run_id) is None
            or verified_attempt != "1"
            or verified_next_version != "16.3.5"
            or verified_compiler_version != "6.0.3"
            or not isinstance(verified_receipt_sha256, str)
            or not compare_digest(verified_receipt_sha256, expected_pin.target_receipt_sha256)
            or not compare_digest(inventory_digest(verified_source_inventory),
                                  expected_pin.source_inventory_sha256)):
        raise ValueError("owned_typescript_producer_provenance_mismatch")
    archive = seal_private_build_inputs(trusted_generated_root_fd, expected_pin)
    admit_private_build_inputs(
        archive, expected_pin, assessed_commit=COMMIT, assessed_tree=TREE,
        verified_source_inventory=verified_source_inventory,
    )
    return archive, sha256(archive).hexdigest()
