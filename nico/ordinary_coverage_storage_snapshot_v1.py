"""Read one active final report claim from the protected canonical PostgreSQL row.

The expected values are routing pins supplied by the trusted final coordinator.
Neither those pins, a plain context file, nor a report receipt grants authority.
Never expose this helper as a request handler or call it on an unmarked run.
"""
from __future__ import annotations

from collections.abc import Mapping
from hmac import compare_digest
import re

from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.exact_source_python_measurement_v1 import NICO, RunBinding
from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport
from nico.ordinary_committed_coverage_readback_v1 import committed_ordinary_coverage
from nico.self_serve_candidate.run_identity import is_requester_run_id

_CLAIM = re.compile(r"frpub_[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{64}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}")
_ACTOR = re.compile(r"github-user-[1-9][0-9]{0,19}")
_PROJECT = re.compile(r"github-repository-[1-9][0-9]{0,19}")
_IDENTITY = ("run_id", "customer_id", "project_id", "repository", "commit_sha", "evidence_ledger_id")
_ERROR = "ordinary_coverage_final_claim_storage_mismatch"


def _nonzero_match(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None and bool(value.strip("0"))


def read_committed_coverage_for_active_final_claim(
    store: ComprehensiveRunStore, *, run_id: str, lease_id: str,
    expected_revision: int, expected_integrity: str, expected_identity: Mapping,
) -> GeneratedCoverageExport:
    """Refuse a moved claim before rendering; retain the existing publication CAS.

    Obtain the actual store from the server-owned bootstrap, never from marker
    data. This performs only one existing read snapshot, no maintenance write,
    and exposes no row/payload, subject credential, connection or lease.
    """
    try:
        if (type(store) is not ComprehensiveRunStore or store._dialect != "postgres"
                or not is_requester_run_id(run_id) or not _nonzero_match(_CLAIM, lease_id)
                or type(expected_revision) is not int or not 0 < expected_revision < 2**63
                or not _nonzero_match(_SHA, expected_integrity) or not isinstance(expected_identity, Mapping)):
            raise ValueError(_ERROR)
        target = tuple(expected_identity[field] for field in _IDENTITY)
        run, customer, project, repository, commit, ledger = target
        if (run != run_id or not _nonzero_match(_ACTOR, customer) or not _nonzero_match(_PROJECT, project)
                or type(repository) is not str or repository.casefold() != NICO
                or not _nonzero_match(_GIT_SHA, commit)
                or ledger != "ledger_comprehensive_" + run_id.removeprefix("comprun_")):
            raise ValueError(_ERROR)

        def use(row, restore):
            # Fixed selected-column contract of _consume_read_snapshot. Missing
            # legacy review commitments would cause restore() to initialize;
            # reject before calling so this path remains strictly read-only.
            if (row[1] is None or row[2] is None or type(row[1]) is not int
                    or row[1] < 0 or not _nonzero_match(_SHA, row[2])
                    or tuple(row[3:9]) != target or row[9] != "running"
                    or type(row[10]) is not int or row[10] != expected_revision
                    or row[11] is not False or not _nonzero_match(_SHA, row[12])
                    or not compare_digest(row[12], expected_integrity)):
                raise ValueError(_ERROR)
            record = restore()
            identity = record["identity"]
            stages = record["stage_results"]
            final = stages[FINAL_REPORT_STAGE_ID]
            execution = final["stage_execution"]
            if (tuple(identity[field] for field in _IDENTITY) != target
                    or record.get("service_id") != "comprehensive"
                    or record.get("status") != row[9] or record.get("revision") != row[10]
                    or record.get("terminal") is not row[11]
                    or not _nonzero_match(_SHA, record.get("integrity_sha256"))
                    or not compare_digest(record["integrity_sha256"], row[12])
                    or record.get("updated_at") != row[13]
                    or record.get("current_stage") != FINAL_REPORT_STAGE_ID
                    or FINAL_REPORT_STAGE_ID in record["completed_stages"]
                    or final.get("stage_id") != FINAL_REPORT_STAGE_ID or final.get("status") != "running"
                    or final.get("reason") != "final_report_background_publication_in_progress"
                    or any(final.get(key) != identity[key] for key in
                           ("run_id", "repository", "commit_sha", "evidence_ledger_id"))
                    or execution.get("lease_id") != lease_id):
                raise ValueError(_ERROR)
            binding = RunBinding(
                repository, run_id, commit, stages["immutable_repository_snapshot"]["snapshot"]["tree_sha"],
                ledger, customer, project,
            )
            projection = committed_ordinary_coverage(record, trusted_scope=binding)
            if type(projection) is not GeneratedCoverageExport:
                raise ValueError("ordinary_coverage_final_claim_proof_missing")
            return projection

        return store._consume_read_snapshot(run_id, use)
    except (IndexError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise ValueError(_ERROR) from None
