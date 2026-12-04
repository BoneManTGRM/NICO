"""Process-local admission join for the protected NICO requester proof only.

The caller independently authenticates the immutable preparation/closure before
passing its factory. This module never accepts credentials, pins, or factory
selection from a request, environment variable, or disk manifest.
"""
from threading import Lock

from nico.nico_commissioned_typescript_inputs_v1 import COMMIT, REPOSITORY, REPOSITORY_ID, TREE
from nico.nico_owned_proof_compiler_v1 import OwnedProofCompiler


class OwnedCompilerAdmission:
    """Bind a vetted compiler once to the original assessment and scan IDs."""

    def __init__(self, *, assessment_id, vetted_factory, app=None):
        if not isinstance(assessment_id, str) or not assessment_id or not callable(vetted_factory):
            raise ValueError("owned_compiler_admission_configuration_invalid")
        self._assessment_id = assessment_id
        self._factory = vetted_factory
        self._app = app
        self._lock = Lock()
        self._compiler = None
        self._scan_id = None

    def commission_for(self, reservation_hash):
        from nico.self_serve_candidate.scanner_dispatch import scan_id

        expected = scan_id(reservation_hash)
        with self._lock:
            if self._compiler is None or self._scan_id != expected:
                raise ValueError("owned_compiler_admission_not_observed")
            return self._compiler.commission

    def scanner_suite(self, context):
        from nico.comprehensive_native_providers import _snapshot, scanner_suite_provider
        from nico.self_serve_candidate.github_source_identity import source_receipt
        from nico.self_serve_candidate.scanner_dispatch import scan_id

        snapshot = _snapshot(context)
        if (context.get("run_id") != self._assessment_id
                or context.get("repository") != REPOSITORY
                or context.get("commit_sha") != COMMIT
                or snapshot.get("status") != "attached"
                or snapshot.get("commit_sha") != COMMIT
                or snapshot.get("tree_sha") != TREE):
            raise ValueError("owned_compiler_admission_snapshot_mismatch")
        accepted_source = source_receipt(context, COMMIT, TREE)
        if (not isinstance(accepted_source, dict)
                or accepted_source.get("repository_id") != REPOSITORY_ID
                or accepted_source.get("commit_sha") != COMMIT
                or accepted_source.get("tree_sha") != TREE
                or snapshot.get("requester_source") != accepted_source):
            raise ValueError("owned_compiler_admission_source_mismatch")
        expected_scan = scan_id(context.get("requester_scan_reservation"))
        with self._lock:
            if self._scan_id is not None and self._scan_id != expected_scan:
                raise ValueError("owned_compiler_admission_reservation_changed")
            # Bind before invoking the factory: a failed admission may retry
            # only for exactly the same reservation, never another scan.
            self._scan_id = expected_scan
            if self._compiler is None:
                compiler = self._factory(self._assessment_id, expected_scan)
                if (type(compiler) is not OwnedProofCompiler
                        or compiler.commission.assessment_id != self._assessment_id
                        or compiler.commission.scan_id != expected_scan):
                    raise ValueError("owned_compiler_admission_factory_mismatch")
                self._compiler = compiler
            compiler = self._compiler
        # Existing provider still verifies both accepted source observations,
        # refuses native applicability, and owns dispatch and recovery.
        return scanner_suite_provider(context, app=self._app, owned_proof_compiler=compiler)
