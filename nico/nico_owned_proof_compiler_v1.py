"""Protected owned-proof adapter. No normal worker or HTTP route installs it."""
from dataclasses import dataclass
from typing import Mapping

from nico.nico_commissioned_typescript_inputs_v1 import (
    COMMIT, REPOSITORY, REPOSITORY_ID, TREE, Commission, observe,
)
from nico.nico_typescript_confined_bridge_v1 import AssessedIdentity
from nico.nico_commissioned_typescript_closure_v1 import load_vetted_mounts


@dataclass(frozen=True)
class OwnedProofCompiler:
    """Construct from independently authenticated process-local commissioning."""

    commission: Commission
    source_inventory: Mapping[str, str]
    source_mount: Mapping[str, bytes]
    generated_archive: bytes
    dependency_mount: Mapping[str, bytes]
    compiler_lib_mount: Mapping[str, bytes]

    @classmethod
    def from_verified_closure(
        cls, *, commission: Commission, source_inventory, source_mount,
        generated_archive, dependency_fd, compiler_lib_fd, dependency_pins,
        compiler_lib_pins,
    ):
        """Protected orchestration must authenticate the receipt and pins first."""
        if type(commission) is not Commission:
            raise ValueError("owned_proof_compiler_commission_missing")
        dependencies, compiler_libraries = load_vetted_mounts(
            dependency_fd=dependency_fd, compiler_lib_fd=compiler_lib_fd,
            dependency_pins=dependency_pins, compiler_lib_pins=compiler_lib_pins,
        )
        return cls(commission, source_inventory, source_mount, generated_archive,
                   dependencies, compiler_libraries)

    def capture(self, spec, workspace, *, job, scan_id, actual_commit_sha):
        """Return the standard tool payload; the worker still owns persistence."""
        from nico.scanner_evidence_pipeline_v1 import (
            _git_text, _owned_typescript_payload, _unavailable,
        )

        observed = None
        if (spec.name == "typescript"
                and job.get("repository") == REPOSITORY
                and job.get("scan_id") == scan_id
                and job.get("requester_execution") == "started"
                and job.get("requester_execution_started_at")
                and actual_commit_sha == COMMIT
                and job.get("snapshot_commit_sha") == COMMIT
                and _git_text(workspace, "rev-parse", "HEAD").lower() == COMMIT
                and _git_text(workspace, "rev-parse", "HEAD^{tree}").lower() == TREE):
            observed = observe(
                commission=self.commission, repository_id=REPOSITORY_ID,
                assessed=AssessedIdentity(REPOSITORY, COMMIT, TREE),
                accepted_source=job.get("requester_source"),
                verified_checkout_source=job.get("verified_checkout_source"),
                assessment_id=job.get("run_id"), scan_id=scan_id,
                source_inventory=self.source_inventory, source_mount=self.source_mount,
                generated_archive=self.generated_archive,
                dependency_mount=self.dependency_mount, compiler_lib_mount=self.compiler_lib_mount,
            )
        if not observed or observed.get("outcome") != "compiler_observed":
            return _unavailable(spec, "commissioned_typescript_inputs_unverified",
                                source="owned_confined_native_typescript")
        return _owned_typescript_payload(spec, workspace, observed)
