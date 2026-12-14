from __future__ import annotations

from typing import Any

from nico.full_assessment_orchestrator import default_full_assessment_handlers
from nico.repository_snapshot import capture_repository_snapshot
from nico.scanner_worker import get_scan
from nico.snapshot_repository_evidence import collect_snapshot_repository_evidence
from nico.snapshot_scanner_worker import start_snapshot_scan


def _snapshot_repository_handler(context: dict[str, Any], _outputs: dict[str, Any]) -> dict[str, Any]:
    snapshot = capture_repository_snapshot(context)
    if snapshot.get("status") != "attached":
        return {
            "status": "blocked",
            "message": "The exact repository commit snapshot could not be captured; deep assessment execution was blocked.",
            "repository_snapshot": snapshot,
            "evidence": {
                "run_id": context.get("run_id") or "",
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_status": snapshot.get("status") or "unavailable",
                "unavailable_data_notes": snapshot.get("unavailable_data_notes") or [],
            },
        }

    repository_evidence, complexity_evidence = collect_snapshot_repository_evidence(context, snapshot)
    if repository_evidence.get("status") != "attached":
        return {
            "status": "blocked",
            "message": "Snapshot-bound repository evidence could not be attached; technical assessment execution was blocked.",
            "repository_snapshot": snapshot,
            "repository_evidence": repository_evidence,
            "complexity_evidence": complexity_evidence,
            "evidence": {
                "run_id": context.get("run_id") or "",
                "repository": context.get("repository") or "",
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_commit_sha": snapshot.get("commit_sha") or "",
                "repository_evidence_status": repository_evidence.get("status") or "unavailable",
                "unavailable_data_notes": repository_evidence.get("unavailable_data_notes") or [],
            },
        }

    files = repository_evidence.get("file_evidence") if isinstance(repository_evidence.get("file_evidence"), dict) else {}
    activity = repository_evidence.get("activity_evidence") if isinstance(repository_evidence.get("activity_evidence"), dict) else {}
    workflows = repository_evidence.get("workflow_evidence") if isinstance(repository_evidence.get("workflow_evidence"), dict) else {}
    dependencies = repository_evidence.get("dependency_evidence") if isinstance(repository_evidence.get("dependency_evidence"), dict) else {}
    return {
        "status": "complete",
        "message": "Exact-commit repository, workflow-configuration, dependency, code-signal, and complexity evidence were attached; operational history remains separately labeled time-window evidence.",
        "repository_snapshot": snapshot,
        "repository_evidence": repository_evidence,
        "complexity_evidence": complexity_evidence,
        "evidence": {
            "run_id": context.get("run_id") or "",
            "repository": context.get("repository") or "",
            "snapshot_id": snapshot.get("snapshot_id") or "",
            "snapshot_commit_sha": snapshot.get("commit_sha") or "",
            "snapshot_tree_sha": snapshot.get("tree_sha") or "",
            "default_branch": snapshot.get("default_branch") or "",
            "repository_evidence_id": repository_evidence.get("evidence_id") or "",
            "complexity_evidence_id": complexity_evidence.get("evidence_id") or "",
            "files_profiled": files.get("files_profiled", 0),
            "dependency_entries": dependencies.get("dependency_entries", 0),
            "workflow_file_count": workflows.get("workflow_file_count", 0),
            "commits_returned": activity.get("commits_returned", 0),
            "pull_requests_returned": activity.get("pull_requests_returned", 0),
            "complexity_files_analyzed": complexity_evidence.get("files_analyzed", 0),
            "unavailable_data_notes": repository_evidence.get("unavailable_data_notes") or [],
            "idempotent_reuse": bool(
                snapshot.get("idempotent_reuse")
                or repository_evidence.get("idempotent_reuse")
                or complexity_evidence.get("idempotent_reuse")
            ),
        },
    }


def _snapshot_from_outputs(outputs: dict[str, Any]) -> dict[str, Any]:
    repo_step = outputs.get("repo_evidence") if isinstance(outputs.get("repo_evidence"), dict) else {}
    return repo_step.get("repository_snapshot") if isinstance(repo_step.get("repository_snapshot"), dict) else {}


def _scan_matches_snapshot(scan: dict[str, Any], snapshot: dict[str, Any], run_id: str) -> bool:
    return bool(
        str(scan.get("run_id") or "") == str(run_id or "")
        and str(scan.get("snapshot_id") or "") == str(snapshot.get("snapshot_id") or "")
        and str(scan.get("snapshot_commit_sha") or "").lower() == str(snapshot.get("commit_sha") or "").lower()
    )


def _scan_progress(scan: dict[str, Any]) -> dict[str, Any]:
    return {
        "scanner_status": scan.get("status") or "unknown",
        "scanner_stage": scan.get("current_stage") or "unknown",
        "scanner_progress_percent": int(scan.get("progress_percent") or 0),
        "active_tool": scan.get("active_tool") or "",
        "tools_requested": scan.get("tools_requested") or [],
        "tools_run": scan.get("tools_run") or [],
    }


def _snapshot_scanner_handler(context: dict[str, Any], outputs: dict[str, Any]) -> dict[str, Any]:
    snapshot = _snapshot_from_outputs(outputs)
    if snapshot.get("status") != "attached":
        return {
            "status": "blocked",
            "message": "Scanner execution requires an attached repository snapshot.",
            "evidence": {"run_id": context.get("run_id") or "", "snapshot_status": snapshot.get("status") or "missing"},
        }

    if context.get("scan_id"):
        scan = get_scan(str(context["scan_id"]))
        if scan.get("status") == "not_found":
            return {
                "status": "unavailable",
                "message": "Requested snapshot-bound scanner run was not found.",
                "scan": scan,
                "evidence": {"run_id": context["run_id"], "scan_id": context["scan_id"], "snapshot_id": snapshot.get("snapshot_id")},
            }
        if not _scan_matches_snapshot(scan, snapshot, context["run_id"]):
            return {
                "status": "blocked",
                "message": "Scanner identity does not match the run and repository snapshot; evidence attachment was blocked.",
                "scan": scan,
                "evidence": {
                    "run_id": context["run_id"],
                    "scan_id": context["scan_id"],
                    "snapshot_id": snapshot.get("snapshot_id"),
                    "snapshot_commit_sha": snapshot.get("commit_sha"),
                    "scanner_run_id": scan.get("run_id"),
                    "scanner_snapshot_id": scan.get("snapshot_id"),
                    "scanner_snapshot_commit_sha": scan.get("snapshot_commit_sha"),
                },
            }
        progress = _scan_progress(scan)
        active_tool = str(progress.get("active_tool") or "").replace("-", " ")
        return {
            "status": scan.get("status") or "unknown",
            "message": (
                f"Snapshot-bound scanner is running {active_tool}."
                if scan.get("status") in {"queued", "running"} and active_tool
                else "Existing scanner run was loaded and matched to the exact assessment snapshot."
            ),
            "scan": scan,
            "evidence": {
                "run_id": context["run_id"],
                "scan_id": scan.get("scan_id") or "",
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_commit_sha": snapshot.get("commit_sha") or "",
                "actual_commit_sha": scan.get("actual_commit_sha") or "",
                "snapshot_match": bool(scan.get("snapshot_match")),
                **progress,
            },
        }

    if not context.get("run_scanners"):
        return {
            "status": "skipped",
            "message": "Snapshot-bound scanner execution was skipped by request; scanner-backed conclusions remain unavailable.",
            "evidence": {
                "run_id": context["run_id"],
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_commit_sha": snapshot.get("commit_sha") or "",
            },
        }

    from nico.assessment_cpp_production_selection import requester_native_context, select_configure_first_contract
    repo_step = outputs.get("repo_evidence") if isinstance(outputs.get("repo_evidence"), dict) else {}
    # Private requester jobs must enter through the mounted requester authority.
    cpp_contract = None if requester_native_context(context) else select_configure_first_contract(repo_step)
    scan = start_snapshot_scan(
        {
            "repository": context["repository"],
            "authorized": True,
            "customer_id": context["customer_id"],
            "project_id": context["project_id"],
            "run_id": context["run_id"],
            "authorized_by": context["authorized_by"],
            "authorization_scope": context["authorization_scope"],
            "snapshot_id": snapshot.get("snapshot_id") or "",
            "snapshot_commit_sha": snapshot.get("commit_sha") or "",
            "provider_access_mode": (
                snapshot.get("access_mode")
                or snapshot.get("provider_access_mode")
                or ""
            ),
            "provider_credential_used": (
                snapshot.get("credential_used")
                if isinstance(snapshot.get("credential_used"), bool)
                else snapshot.get("provider_credential_used")
            ),
            "tools": context.get("tools") or [],
        },
        **({"cpp_contract": cpp_contract} if cpp_contract is not None else {})
    )
    if scan.get("status") == "blocked":
        return {
            "status": "blocked",
            "message": "Snapshot-bound scanner execution was blocked.",
            "scan": scan,
            "evidence": {
                "run_id": context["run_id"],
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_commit_sha": snapshot.get("commit_sha") or "",
            },
        }
    return {
        "status": scan.get("status") or "queued",
        "message": "Modern snapshot-bound dependency, static, secret, and history-aware scanners were queued for the exact captured commit.",
        "scan": scan,
        "evidence": {
            "run_id": context["run_id"],
            "scan_id": scan.get("scan_id") or "",
            "snapshot_id": snapshot.get("snapshot_id") or "",
            "snapshot_commit_sha": snapshot.get("commit_sha") or "",
            **_scan_progress(scan),
        },
    }


def _snapshot_evidence_attachment_handler(context: dict[str, Any], outputs: dict[str, Any]) -> dict[str, Any]:
    scanner_step = outputs.get("scanner_worker") if isinstance(outputs.get("scanner_worker"), dict) else {}
    scan = scanner_step.get("scan") if isinstance(scanner_step.get("scan"), dict) else {}
    snapshot = _snapshot_from_outputs(outputs)
    scan_id = str(scan.get("scan_id") or context.get("scan_id") or "")
    if not scan_id:
        return {
            "status": "skipped",
            "message": "No snapshot-bound scanner run exists, so scanner evidence remains unavailable.",
            "evidence": {"run_id": context["run_id"], "snapshot_id": snapshot.get("snapshot_id") or "", "scan_id": ""},
        }
    if scanner_step.get("status") in {"blocked", "failed", "unavailable"}:
        return {
            "status": scanner_step.get("status"),
            "message": "Snapshot-bound scanner evidence could not be attached.",
            "evidence": {
                "run_id": context["run_id"],
                "scan_id": scan_id,
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "scanner_status": scanner_step.get("status"),
            },
        }
    if scan.get("status") in {"queued", "running"}:
        return {
            "status": "pending",
            "message": "Snapshot-bound scanner execution is still running.",
            "evidence": {
                "run_id": context["run_id"],
                "scan_id": scan_id,
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_commit_sha": snapshot.get("commit_sha") or "",
                **_scan_progress(scan),
            },
        }
    if scan.get("status") != "complete" or not scan.get("snapshot_match"):
        return {
            "status": "unavailable",
            "message": "Scanner output did not prove execution against the captured snapshot and was not attached as completed evidence.",
            "evidence": {
                "run_id": context["run_id"],
                "scan_id": scan_id,
                "snapshot_id": snapshot.get("snapshot_id") or "",
                "snapshot_commit_sha": snapshot.get("commit_sha") or "",
                "actual_commit_sha": scan.get("actual_commit_sha") or "",
                "snapshot_match": bool(scan.get("snapshot_match")),
                "scanner_status": scan.get("status") or "unknown",
            },
        }

    results = scan.get("scanner_results") if isinstance(scan.get("scanner_results"), list) else []
    summary = scan.get("finding_summary") if isinstance(scan.get("finding_summary"), dict) else {}
    evidence = {
        "status": "attached",
        "run_id": context["run_id"],
        "scan_id": scan_id,
        "snapshot_id": snapshot.get("snapshot_id") or "",
        "snapshot_commit_sha": snapshot.get("commit_sha") or "",
        "actual_commit_sha": scan.get("actual_commit_sha") or "",
        "snapshot_match": True,
        "scanner_status": "complete",
        "tools_requested": scan.get("tools_requested") or [],
        "tools_run": scan.get("tools_run") or [],
        "unavailable_tools": scan.get("unavailable_tools") or [],
        "failed_tools": scan.get("failed_tools") or [],
        "timed_out_tools": scan.get("timed_out_tools") or [],
        "full_history_verified_tools": scan.get("full_history_verified_tools") or [],
        "scanner_results_count": len(results),
        "scanner_results": results,
        "finding_summary": summary,
        "finding_count": int(scan.get("finding_count") or summary.get("raw_total") or 0),
        "material_finding_count": int(scan.get("material_finding_count") or summary.get("material_total") or 0),
        "review_required_finding_count": int(scan.get("review_required_finding_count") or summary.get("review_required_total") or 0),
        "excluded_test_only_finding_count": int(scan.get("excluded_test_only_finding_count") or summary.get("excluded_test_only_total") or 0),
        "evidence_summary": scan.get("evidence_summary") if isinstance(scan.get("evidence_summary"), dict) else {},
        "unavailable_data_notes": scan.get("unavailable_data_notes") or [],
        "secret_redaction_applied": bool(scan.get("secret_redaction_applied")),
        "redaction_policy_applied": bool(scan.get("redaction_policy_applied")),
        "retention_note": scan.get("retention_note") or "Snapshot-bound scanner evidence was loaded from the retained scanner record.",
        "human_review_required": True,
        "code_modification_allowed": False,
        "draft_pr_creation_allowed": False,
    }
    return {
        "status": "complete",
        "message": "Completed modern scanner evidence was attached only after run ID, exact commit snapshot, finding-triage, and history-scope verification.",
        "scanner_evidence": evidence,
        "evidence": evidence,
    }


def snapshot_bound_assessment_handlers() -> dict[str, Any]:
    handlers = default_full_assessment_handlers()
    handlers["repo_evidence"] = _snapshot_repository_handler
    handlers["scanner_worker"] = _snapshot_scanner_handler
    handlers["evidence_attachment"] = _snapshot_evidence_attachment_handler
    return handlers
