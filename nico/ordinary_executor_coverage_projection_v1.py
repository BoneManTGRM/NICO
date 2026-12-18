"""Redacted operator projection, not an authorization or coverage receipt.

Read only from the actual executor process under an existing approved
operator path. An independent live deployment binding is required before
using the output. No claim, lease, target or deployment identity is asserted.
"""
from __future__ import annotations

import os


def project_executor_coverage_policy() -> dict[str, object]:
    from nico import anonymous_git_overflow_v1 as overflow
    from nico import comprehensive_stage_background_v2 as background
    from nico import comprehensive_stage_execution_timeout_v1 as timeout
    from nico import exact_source_python_measurement_v1 as python
    from nico import full_source_archive_profile_v1 as source
    from nico import hosted_assessment as hosted
    from nico import ordinary_workflow_receipt as workflow

    return {
        "kind": "nico.ordinary_executor_coverage_configuration_observation.v1",
        "deployment_binding": "not_established_by_projection",
        "target_binding": "not_established_by_projection",
        "coverage_opt_in": os.getenv(background._ORDINARY_COVERAGE_OPT_IN) == "1",
        "overflow_run_admission": "unknown_without_authorized_stage",
        "stage_timeout_seconds": timeout._timeout_seconds(),
        "source_limits": {
            "archive_bytes": source.MAX_ARCHIVE_BYTES,
            "files": source.MAX_SOURCE_FILES,
            "file_bytes": source.MAX_SOURCE_FILE_BYTES,
            "total_bytes": source.MAX_TOTAL_SOURCE_BYTES,
            "separate_text_files": hosted.MAX_TEXT_FILES,
            "text_file_bytes": hosted.MAX_FILE_BYTES,
        },
        "shared_coverage_architecture_overflow_limits": {
            "files": overflow._MAX_FILES,
            "bytes": overflow._MAX_BYTES,
            "frame_bytes": overflow._FRAME,
            "also_limited_by_remaining_source_bytes": True,
        },
        "workflow_limits": {
            "files": workflow.MAX_WORKFLOW_FILES,
            "file_bytes": workflow.MAX_WORKFLOW_BYTES,
            "total_bytes": workflow.MAX_TOTAL_BYTES,
        },
        "python_limits": {
            "tree_entries": python._MAX_ENTRIES,
            "ci_paths": python._CI_MAX,
            "roles": {
                role: {"file_bytes": per_file, "role_bytes": per_role, "seconds": seconds}
                for role, (per_file, per_role, seconds) in sorted(python._LIMITS.items())
            },
        },
        "primary_raw_completeness": "unknown_without_same_run_read",
        "workflow_completeness": "unknown_without_exact_tree_evidence",
        "measured_coverage": "unknown_without_same_run_analyzer_receipts",
    }
