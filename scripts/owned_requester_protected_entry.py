"""Protected process entry for a future, separately commissioned requester proof.

The protected caller supplies an independently approved scope. After checking it,
this entry borrows compiler material from the fixed process-local producer.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import re

from scripts.owned_requester_proof_preflight import REF, REPOSITORY, verify
from scripts import owned_requester_evidence_job as job

_SHA = re.compile(r"[0-9a-f]{40}")
_RUN = re.compile(r"[1-9][0-9]{0,19}")
_WORKFLOW = ".github/workflows/nico-ci.yml"


@dataclass(frozen=True)
class ProtectedProofScope:
    """Independent approved values, never projected from this process's env."""
    commit: str
    tree: str
    producer_workflow_sha: str
    run_id: str


def run_protected(*, checkout: Path, expected: ProtectedProofScope) -> None:
    if (type(expected) is not ProtectedProofScope
            or any(not isinstance(v, str) or not _SHA.fullmatch(v) for v in
                   (expected.commit, expected.tree, expected.producer_workflow_sha))
            or not isinstance(expected.run_id, str) or not _RUN.fullmatch(expected.run_id)):
        raise ValueError("protected_owned_proof_scope_missing")
    required = {
        "GITHUB_RUN_ID": expected.run_id,
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_REF": f"{REPOSITORY}/{_WORKFLOW}@{REF}",
        "GITHUB_WORKFLOW_SHA": expected.producer_workflow_sha,
        "GITHUB_SHA": expected.commit,
        "NICO_COMMISSIONED_OWNED_REQUESTER_PROOF": "1",
    }
    if any(os.environ.get(k) != v for k, v in required.items()):
        raise ValueError("protected_owned_proof_scope_mismatch")
    # Existing verifier also authenticates the runner role/branch/repository
    # identity and exact checkout and confines both database URLs to loopback.
    verify(checkout, expected.commit, expected.tree)
    from scripts.owned_compiler_material_producer import open_compiler_material

    with open_compiler_material(checkout=checkout, expected=expected) as material:
        job.proof(expected.commit, expected.tree, verified_compiler_material=material)
