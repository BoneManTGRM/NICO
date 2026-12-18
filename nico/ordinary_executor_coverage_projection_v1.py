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


def emit_executor_coverage_startup_observation() -> bool:
    """Optional deployment-log observation, never an assessment or authority."""
    if os.getenv("NICO_OWNER_COVERAGE_STARTUP_OBSERVATION") != "1":
        return False

    import json
    import logging
    import re

    commit = os.getenv("RAILWAY_GIT_COMMIT_SHA", "")
    deployment = os.getenv("RAILWAY_DEPLOYMENT_ID", "")
    if (re.fullmatch(r"[0-9a-f]{40}", commit) is None or not commit.strip("0")
            or re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", deployment) is None):
        return False

    def limits_only(value, depth=0):
        if type(value) in (int, float):
            return 0 <= value <= 2**40
        return (depth < 4 and type(value) is dict and 0 < len(value) <= 24
                and all(type(key) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key)
                        and limits_only(child, depth + 1) for key, child in value.items()))

    try:
        observed = project_executor_coverage_policy()
        sections = ("source_limits", "shared_coverage_architecture_overflow_limits",
                    "workflow_limits", "python_limits")
        limits = {section: observed[section] for section in sections}
        shared = dict(limits["shared_coverage_architecture_overflow_limits"])
        shares_source_bytes = shared.pop("also_limited_by_remaining_source_bytes")
        limits["shared_coverage_architecture_overflow_limits"] = shared
        if (shares_source_bytes is not True or not limits_only(limits)
                or type(observed["stage_timeout_seconds"]) not in (float, int)
                or not 0 < observed["stage_timeout_seconds"] <= 86400
                or type(observed["coverage_opt_in"]) is not bool):
            return False
        message = {
            "schema": "nico.ordinary.coverage-startup-observation.v1",
            "deployment_id_claim": deployment,
            "commit_sha_claim": commit,
            "scope": "startup_process_only",
            "coverage_opt_in": observed["coverage_opt_in"],
            "stage_timeout_seconds": observed["stage_timeout_seconds"],
            "overflow_shares_remaining_source_bytes": True,
            "limits": limits,
            "target_or_run_bound": False,
            "runtime_timing_measured": False,
        }
        logging.getLogger("uvicorn.error").info(
            "NICO_COVERAGE_STARTUP %s", json.dumps(message, sort_keys=True, allow_nan=False)
        )
        return True
    except Exception:
        # An unavailable observation must not change application availability.
        return False
