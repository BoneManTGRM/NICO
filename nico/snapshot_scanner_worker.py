from __future__ import annotations

import re
import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import uuid4

from nico import scanner_tool_runners as tool_runners
from nico.dependency_materiality import classify_dependency_finding
from nico import scanner_worker as base
from nico.storage import STORE
from nico.worker_execution import WorkerWorkspace, WorkerCleanupError, scanner_suite_deadline, WorkerLimits, run_command

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
_EXCLUDED_PATH_PARTS = {"tests", "test", "fixtures", "fixture", "examples", "example", "samples", "sample"}


class RepositoryExecutionLimit(Exception):
    """Retain an exact-source execution boundary after checkout cleanup."""

    def __init__(self, commit_sha: str, observed_bytes: int, limit_bytes: int, *, size_observation: dict | None = None):
        self.commit_sha = commit_sha
        self.evidence = {
            "reason": "repository_size_limit_exceeded",
            "observed_bytes": observed_bytes,
            "limit_bytes": limit_bytes,
            "commit_sha": commit_sha,
            "scanner_execution_permitted": False,
        }
        if size_observation is not None:
            self.evidence["size_observation"] = size_observation
            self.evidence["size_population"] = next(iter(size_observation.get("exceeded_limits") or []), "unverified")
            if not size_observation.get("exceeded_limits"):
                self.evidence["reason"] = "repository_size_unverified"
        population = self.evidence.get("size_population", "checkout")
        message = ("Repository size could not be established; scanner execution is unavailable."
                   if self.evidence["reason"] == "repository_size_unverified" else
                   f"Repository {population} exceeds scanner size limit: {observed_bytes} observed bytes, {limit_bytes} byte limit.")
        super().__init__(message)


def _git(command: list[str], *, cwd: Path | None, env: dict[str, str], timeout: int = 90) -> subprocess.CompletedProcess[str]:
    result = run_command(
        command, cwd=cwd or Path.cwd(), extra_env=env,
        limits=WorkerLimits(timeout_seconds=timeout, max_output_chars=20 * 1024 * 1024),
    )
    if result.timed_out:
        # Preserve the acquisition caller's existing timeout exception contract.
        raise subprocess.TimeoutExpired(command, timeout, output=result.stdout.encode('utf-8'), stderr=result.stderr.encode('utf-8'))
    stderr = result.stderr
    if result.output_limit_exceeded:
        stderr += "\nGit diagnostic output exceeded the bounded capture limit."
    return subprocess.CompletedProcess(command, result.returncode, result.stdout, stderr)



def clone_repository_at_snapshot(
    repository: str,
    commit_sha: str,
    workspace: Path,
    env: dict[str, str],
) -> tuple[Path | None, str, list[str]]:
    """Clone and verify the exact commit selected by the assessment snapshot."""

    if shutil.which("git") is None:
        return None, "", ["git is unavailable in this worker image; snapshot-bound repository clone was skipped."]
    if not _COMMIT_SHA_RE.fullmatch(str(commit_sha or "")):
        return None, "", ["A valid full repository snapshot commit SHA is required before scanner execution."]

    repo_path = workspace / "repo"
    clone = _git(
        ["git", "clone", "--filter=blob:none", "--no-checkout", base.safe_repo_url(repository), str(repo_path)],
        cwd=None,
        env=env,
    )
    clone_preview, _ = base.redact((clone.stdout or "") + "\n" + (clone.stderr or ""))
    if clone.returncode != 0:
        return None, "", [f"snapshot-bound git clone failed: {clone_preview[:1000]}"]

    fetch = _git(["git", "fetch", "--depth", "1", "origin", commit_sha], cwd=repo_path, env=env)
    fetch_preview, _ = base.redact((fetch.stdout or "") + "\n" + (fetch.stderr or ""))
    if fetch.returncode != 0:
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, "", [f"exact snapshot commit could not be fetched: {fetch_preview[:1000]}"]

    checkout = _git(["git", "checkout", "--detach", commit_sha], cwd=repo_path, env=env)
    checkout_preview, _ = base.redact((checkout.stdout or "") + "\n" + (checkout.stderr or ""))
    if checkout.returncode != 0:
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, "", [f"exact snapshot commit could not be checked out: {checkout_preview[:1000]}"]

    resolved = _git(["git", "rev-parse", "HEAD"], cwd=repo_path, env=env, timeout=30)
    actual_sha = (resolved.stdout or "").strip().lower()
    if resolved.returncode != 0 or actual_sha != commit_sha.lower():
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, actual_sha, ["Scanner checkout did not match the assessment snapshot commit; scanner execution was blocked."]

    size = base.directory_size(repo_path)
    if size > base.MAX_REPO_BYTES:
        shutil.rmtree(repo_path, ignore_errors=True)
        return None, actual_sha, [f"repository exceeds max size limit: {size} bytes > {base.MAX_REPO_BYTES} bytes"]
    return repo_path, actual_sha, []


# The production requester producer and private issuance use the same population.
# This is distinct from the generic assessment wrapper's legacy built-in tools.
REQUESTER_PARENT_ANALYZERS = (
    "pip-audit", "npm-audit", "osv-scanner", "bandit", "semgrep",
    "eslint", "typescript", "gitleaks", "trufflehog",
)


def _requested_tool_names(payload: dict[str, Any]) -> list[str]:
    requested = [str(item or "").strip().lower() for item in payload.get("tools") or [] if str(item or "").strip()]
    names = requested or REQUESTER_PARENT_ANALYZERS
    return list(dict.fromkeys(names))


def _requested_specs(payload: dict[str, Any]) -> list[tool_runners.ScannerToolSpec]:
    by_name = {spec.name: spec for spec in tool_runners.TOOL_SPECS}
    names = _requested_tool_names(payload)
    return [by_name[name] for name in names if name in by_name]


def _tool_name(item: dict[str, Any]) -> str:
    return str(item.get("tool") or item.get("scanner") or "unknown")


def _finding_path(finding: dict[str, Any]) -> str:
    return str(
        finding.get("dependency_path")
        or finding.get("source_path")
        or finding.get("file_path")
        or finding.get("filename")
        or finding.get("path")
        or finding.get("filePath")
        or ((finding.get("source") or {}).get("path") if isinstance(finding.get("source"), dict) else "")
        or ""
    ).replace("\\", "/")


def _test_or_example_path(path: str) -> bool:
    parts = [part.lower() for part in Path(path).parts]
    filename = parts[-1] if parts else ""
    return bool(
        any(part in _EXCLUDED_PATH_PARTS for part in parts)
        or filename.startswith("test_")
        or filename.endswith("_test.py")
        or filename.endswith(".test.ts")
        or filename.endswith(".test.tsx")
        or filename.endswith(".spec.ts")
        or filename.endswith(".spec.tsx")
    )


def _severity(finding: dict[str, Any]) -> str:
    text = " ".join(
        str(value or "").lower()
        for value in (
            finding.get("severity"),
            finding.get("issue_severity"),
            finding.get("level"),
            finding.get("confidence"),
            (finding.get("extra") or {}).get("severity") if isinstance(finding.get("extra"), dict) else "",
            (finding.get("database_specific") or {}).get("severity") if isinstance(finding.get("database_specific"), dict) else "",
        )
    )
    if "critical" in text:
        return "critical"
    if "high" in text or "error" in text:
        return "high"
    if "medium" in text or "moderate" in text or "warning" in text:
        return "medium"
    if "low" in text or "info" in text:
        return "low"
    return "unknown"


def _tool_triage(item: dict[str, Any]) -> dict[str, int]:
    findings = [finding for finding in item.get("findings") or [] if isinstance(finding, dict)]
    tool = _tool_name(item)
    category = str(item.get("category") or "unknown")
    # Test/example placement does not establish that a credential is harmless.
    # Keep secret summary counts aligned with the evidence-backed review boundary.
    excluded_test_only = 0 if category == "secret" else sum(1 for finding in findings if _test_or_example_path(_finding_path(finding)))
    production = findings if category == "secret" else [finding for finding in findings if not _test_or_example_path(_finding_path(finding))]

    if tool == "bandit" and isinstance(item.get("bandit_triage"), dict):
        triage = item["bandit_triage"]
        blocking = int(triage.get("blocking_count") or 0) + int(triage.get("unresolved_high_confidence_count") or 0)
        review = int(triage.get("needs_review_count") or 0)
        approved = int(triage.get("approved_count") or 0)
        return {
            "raw": len(findings),
            "material": max(0, blocking),
            "review_required": max(0, review),
            "approved_or_nonblocking": max(0, approved),
            "excluded_test_only": excluded_test_only,
        }

    high = sum(1 for finding in production if _severity(finding) in {"high", "critical"})
    medium = sum(1 for finding in production if _severity(finding) == "medium")
    if category == "secret":
        verified = sum(1 for finding in production if bool(finding.get("Verified") or finding.get("verified")))
        return {
            "raw": len(findings),
            "material": verified,
            "review_required": max(0, len(production) - verified),
            "approved_or_nonblocking": 0,
            "excluded_test_only": excluded_test_only,
        }
    if category == "dependency":
        classified = [classify_dependency_finding(finding) for finding in findings]
        item["findings"] = classified
        item["dependency_dispositions"] = classified
        material = 0
        review = 0
        approved = 0
        excluded = 0
        for finding in classified:
            if _test_or_example_path(_finding_path(finding)) or str(finding.get("scope") or "").lower() in {
                "test", "tests", "testing", "development", "dev", "non_production"
            }:
                excluded += 1
            elif finding.get("disposition") == "verified_material":
                material += 1
            elif finding.get("disposition") == "verified_non_material":
                approved += 1
            else:
                review += 1
        item["dependency_disposition_summary"] = {
            "material": material,
            "review_required": review,
            "verified_non_material": approved,
            "excluded_test_only": excluded,
            "materiality_requires_complete_disposition": True,
        }
        return {
            "raw": len(findings),
            "material": material,
            "review_required": review,
            "approved_or_nonblocking": approved,
            "excluded_test_only": excluded,
        }
    return {
        "raw": len(findings),
        "material": high,
        "review_required": medium + sum(1 for finding in production if _severity(finding) in {"low", "unknown"}),
        "approved_or_nonblocking": 0,
        "excluded_test_only": excluded_test_only,
    }


def _finding_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    by_category: dict[str, Counter[str]] = {}
    by_tool: dict[str, dict[str, int]] = {}
    for item in results:
        tool = _tool_name(item)
        category = str(item.get("category") or "unknown")
        triage = _tool_triage(item)
        by_tool[tool] = triage
        counts = by_category.setdefault(category, Counter())
        for key, value in triage.items():
            counts[key] += value
    category_payload = {category: dict(sorted(counts.items())) for category, counts in sorted(by_category.items())}
    return {
        "raw_total": sum(item.get("raw", 0) for item in by_tool.values()),
        "material_total": sum(item.get("material", 0) for item in by_tool.values()),
        "review_required_total": sum(item.get("review_required", 0) for item in by_tool.values()),
        "approved_or_nonblocking_total": sum(item.get("approved_or_nonblocking", 0) for item in by_tool.values()),
        "excluded_test_only_total": sum(item.get("excluded_test_only", 0) for item in by_tool.values()),
        "by_tool": dict(sorted(by_tool.items())),
        "by_category": category_payload,
        "truth_model": "dependency materiality requires advisory, installed package/version, fixed version, dependency path, verified production scope, and verified reachability; unresolved and test-only findings remain separately disclosed",
    }


def _persist_snapshot_scan(record: dict[str, Any], store=None) -> bool:
    active = store if store is not None else STORE
    if record.get('cpp_worker_child') or record.get('requester_execution'):
        from nico.assessment_cpp_integration import publish_cpp_parent
        if not publish_cpp_parent(record, getattr(active, 'adapter', active)):
            return False
        base.SCAN_JOBS[record['scan_id']] = deepcopy(record)
    else:
        record.update({key: data for key, data in base.SCAN_JOBS.get(record['scan_id'], {}).items()
                       if key.startswith('heartbeat_') or key.startswith('tool_')})
        active.put('scanner_runs', record['scan_id'], record)
        base.SCAN_JOBS[record['scan_id']] = deepcopy(record)
    return True


def _cleanup_control_identity(payload: dict[str, Any]) -> dict[str, str]:
    return {
        'customer_id': str(payload.get('customer_id') or 'default_customer'),
        'project_id': str(payload.get('project_id') or 'default_project'),
        'run_id': str(payload.get('run_id') or ''),
        'repository': str(payload.get('repository') or ''),
        'snapshot_commit_sha': str(payload.get('snapshot_commit_sha') or '').lower(),
    }


def _cleanup_control_id(payload: dict[str, Any]) -> str:
    identity = _cleanup_control_identity(payload)
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return 'scanner_cleanup_block_' + digest


def _cleanup_control(payload: dict[str, Any]) -> dict[str, Any] | None:
    # Exact primary-key read of a small control record, never historical payloads.
    record = STORE.get('audit_log', _cleanup_control_id(payload))
    if record is not None and (
        record.get('record_kind') != 'scanner_cleanup_control.v1'
        or record.get('cleanup_identity') != _cleanup_control_identity(payload)
        or record.get('cleanup_unconfirmed') is not True
    ):
        raise WorkerCleanupError('invalid cleanup control; admission blocked')
    return record


def _run_snapshot_scan(scan_id: str, payload: dict[str, Any], *, execution_record=None, owned_proof_compiler=None) -> None:
    job = deepcopy(execution_record if execution_record is not None else base.SCAN_JOBS[scan_id])
    job.setdefault('scan_id', scan_id)
    durable = STORE.get('scanner_runs', scan_id)
    if isinstance(durable, dict) and durable.get('cleanup_unconfirmed') is True:
        base.SCAN_JOBS[scan_id] = deepcopy(durable)
        return
    if _cleanup_control(payload) is not None:
        return
    customer_id = payload.get("customer_id") or "default_customer"
    project_id = payload.get("project_id") or "default_project"
    job["status"] = "running"
    job["current_stage"] = "snapshot_checkout"
    job["progress_percent"] = 10
    job["updated_at"] = base.now_iso()
    if not _persist_snapshot_scan(job):
        return

    results: list[dict[str, Any]] = []
    unavailable_notes: list[str] = []
    redaction_applied = False
    repo_size = 0
    execution_limit: dict[str, Any] = {}
    actual_commit_sha = ""
    specs = _requested_specs(payload)
    requested_names = _requested_tool_names(payload)
    started = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="nico-snapshot-scan-") as workspace_name:
        workspace_root = Path(workspace_name)
        env = base.clean_env(workspace_root)
        provider_access_mode = str(payload.get("provider_access_mode") or "")
        if provider_access_mode:
            env["NICO_PROVIDER_ACCESS_MODE"] = provider_access_mode
            env["NICO_PROVIDER_CREDENTIAL_USED"] = (
                "true" if payload.get("provider_credential_used") is True else "false"
            )
        try:
            if job.get("requester_execution"):
                from nico.self_serve_candidate.github_source_identity import checkout_requester_scan

                repo_path, actual_commit_sha, clone_notes = checkout_requester_scan(job, workspace_root, env)
                if repo_path:
                    job["verified_checkout_source"] = deepcopy(job["requester_source"])
            else:
                repo_path, actual_commit_sha, clone_notes = clone_repository_at_snapshot(
                    str(payload.get("repository") or ""),
                    str(payload.get("snapshot_commit_sha") or ""),
                    workspace_root,
                    env,
                )
            unavailable_notes.extend(clone_notes)
            if repo_path:
                size_observation = base.repository_size_observation(repo_path)
                repo_size = size_observation["source_bytes"]
                job["repository_size_observation"] = size_observation
                from nico.node_scanner_applicability_v1 import inspect_node_inputs
                from nico.scanner_package_inventory_v1 import inspect_package_sources
                workspace = WorkerWorkspace(
                    root=workspace_root,
                    node_input_inventory=inspect_node_inputs(
                        repo_path, actual_commit_sha, requester_scope=bool(job.get("requester_execution")),
                    ),
                    package_input_inventory=inspect_package_sources(repo_path, actual_commit_sha),
                )
                job["current_stage"] = "scanner_suite"
                job["progress_percent"] = 20
                if not _persist_snapshot_scan(job):
                    return
                suite_deadline = time.monotonic() + base.TOTAL_SCAN_TIMEOUT_SECONDS
                job['scanner_suite_budget_seconds'] = base.TOTAL_SCAN_TIMEOUT_SECONDS
                for index, spec in enumerate(specs, start=1):
                    job["active_tool"] = spec.name
                    job["progress_percent"] = 20 + round((index - 1) / max(1, len(specs)) * 70)
                    job["updated_at"] = base.now_iso()
                    if not _persist_snapshot_scan(job):
                        return
                    try:
                        if time.monotonic() >= suite_deadline:
                            result = {
                                'tool': spec.name, 'category': spec.category, 'status': 'unavailable',
                                'reason': 'scanner_suite_deadline_exhausted_before_launch',
                                'execution_observed': False, 'execution_observed_for_this_report': False,
                                'verified': False, 'verified_complete': False, 'completed': False,
                                'verified_for_this_report': False, 'findings': [],
                                'commit_sha': actual_commit_sha,
                            }
                        else:
                            with scanner_suite_deadline(suite_deadline):
                                if owned_proof_compiler is not None and spec.name == "typescript":
                                    result = owned_proof_compiler.capture(
                                        spec, workspace, job=job, scan_id=scan_id,
                                        actual_commit_sha=actual_commit_sha,
                                    )
                                else:
                                    result = tool_runners.run_scanner_tool(spec, workspace)
                            if time.monotonic() >= suite_deadline:
                                result.update(status='timeout', execution_state='timeout', timed_out=True, completed=False,
                                              verified=False, verified_complete=False,
                                              failure_reason='scanner_suite_deadline_exhausted',
                                              failure_or_unavailable_reason='scanner_suite_deadline_exhausted',
                                              verified_for_this_report=False,
                                              output_capture_complete=False,
                                              reason='scanner_suite_deadline_exhausted')
                    except Exception as exc:  # pragma: no cover - defensive per-tool boundary
                        result = {
                            "tool": spec.name,
                            "status": "failed",
                            "category": spec.category,
                            "reason": f"{spec.name} failed safely inside the snapshot worker: {type(exc).__name__}",
                            "findings": [],
                            "verified_for_this_report": False,
                            "current_run": True,
                            "scans_git_history": spec.scans_git_history,
                        }
                    # Commit original compressed bytes before this tool result
                    # can be retained or published as successfully captured.
                    from nico.scanner_raw_artifact_storage_v1 import persist_scanner_result
                    result = persist_scanner_result(result, binding={
                        "run_id": str(payload.get("run_id") or ""),
                        "scan_id": scan_id,
                        "customer_id": customer_id,
                        "project_id": project_id,
                        "repository": str(payload.get("repository") or ""),
                        "commit_sha": actual_commit_sha,
                        "scanner_name": spec.name,
                    })
                    redaction_applied = redaction_applied or "[REDACTED]" in str(result)
                    results.append(result)
                # Reserve once durably before capture. A restarted invocation must
                # not spend another source budget after an interrupted attempt.
                if 'candidate_source_capture_attempted' not in job:
                    job['candidate_source_capture_attempted'] = True
                    if not _persist_snapshot_scan(job):
                        return
                    from nico.candidate_workspace_capture_v1 import capture_workspace
                    job['candidate_source_observations'] = capture_workspace(
                        repo_path, payload, actual_commit_sha, results, env=env)
        except WorkerCleanupError:
            # A control-plane abort must not become an ordinary per-tool failure,
            # nor strand a durable running job after its daemon thread exits.
            # Persist the exact-key admission block first. It also blocks a retry
            # if terminal-job persistence subsequently fails. Existing table only;
            # no findings/source/output are copied into this control record.
            control_id = _cleanup_control_id(payload)
            STORE.put('audit_log', control_id, {
                **_cleanup_control_identity(payload), 'audit_id': control_id,
                'action': 'scanner.cleanup_unconfirmed_control',
                'record_kind': 'scanner_cleanup_control.v1',
                'cleanup_identity': _cleanup_control_identity(payload),
                'blocked_scan_id': scan_id, 'status': 'blocked',
                'cleanup_unconfirmed': True, 'terminal': True, 'retryable': False,
                'automatic_resume': False, 'human_review_required': True,
                'client_delivery_allowed': False,
            })
            job.update(status='blocked', terminal=True, retryable=False,
                       automatic_resume=False, cleanup_unconfirmed=True,
                       current_stage='worker_cleanup_unconfirmed',
                       error_code='worker_cleanup_unconfirmed',
                       updated_at=base.now_iso(), completed_at=base.now_iso(),
                       scanner_results=deepcopy(results),
                       actual_commit_sha=actual_commit_sha,
                       human_review_required=True, client_delivery_allowed=False,
                       unavailable_data_notes=['Worker cleanup could not be confirmed; operator reconciliation required.'])
            if not _persist_snapshot_scan(job):
                raise WorkerCleanupError('terminal cleanup block persistence unconfirmed')
            return
        except RepositoryExecutionLimit as exc:
            actual_commit_sha = exc.commit_sha
            execution_limit = dict(exc.evidence)
            repo_size = execution_limit["observed_bytes"]
            unavailable_notes.append(str(exc))
            results = [{
                "tool": spec.name, "category": spec.category,
                "status": "unavailable", "execution_state": "unavailable",
                "reason": execution_limit["reason"],
                "execution_limit": dict(execution_limit),
                "applicability_state": "applicability_unproven",
                "applicability_reason": "Scanner target inventory was not established before the execution limit.",
                "applicable": None, "execution_observed": False,
                "verified_for_this_report": False, "completed": False,
                "commit_sha": actual_commit_sha, "findings": [],
                "scans_git_history": spec.scans_git_history,
            } for spec in specs]
        except Exception as exc:  # pragma: no cover - defensive worker boundary
            unavailable_notes.append(f"Snapshot-bound worker failed safely: {type(exc).__name__}")

    supported_names = {spec.name for spec in specs}
    for name in requested_names:
        if name not in supported_names:
            results.append({'tool': name, 'scanner_name': name, 'status': 'unavailable',
                'execution_state': 'unavailable', 'applicability_state': 'unproven',
                'completed': False, 'verified_complete': False, 'verified_for_this_report': False,
                'execution_observed_for_this_report': False, 'findings': [],
                'raw_artifact_retention_complete': False,
                'reason': 'This requested tool is not supported by the snapshot scanner runner.',
                'human_review_required': True, 'client_delivery_allowed': False})
    unavailable = [_tool_name(item) for item in results if item.get("status") == "unavailable"]
    failed = [_tool_name(item) for item in results if item.get("status") in {"failed", "error"}]
    timed_out = [_tool_name(item) for item in results if item.get("status") == "timeout"]
    completed = [_tool_name(item) for item in results if item.get("status") == "completed"]
    snapshot_match = bool(actual_commit_sha) and actual_commit_sha == str(payload.get("snapshot_commit_sha") or "").lower()
    summary = _finding_summary(results)
    history_tools = [
        _tool_name(item)
        for item in results
        if item.get("scans_git_history") and item.get("status") == "completed" and item.get("full_history_verified") is True
    ]
    job.update(
        {
            "status": "complete" if snapshot_match and not execution_limit else "unavailable",
            "current_stage": "execution_limited" if execution_limit else "complete" if snapshot_match else "snapshot_verification_failed",
            "execution_limit": execution_limit,
            "progress_percent": 100,
            "updated_at": base.now_iso(),
            "completed_at": base.now_iso(),
            "duration_seconds": round(time.monotonic() - started, 2),
            "run_id": payload.get("run_id") or job.get("run_id") or "",
            "snapshot_id": payload.get("snapshot_id") or "",
            "snapshot_commit_sha": payload.get("snapshot_commit_sha") or "",
            "actual_commit_sha": actual_commit_sha,
            "snapshot_match": snapshot_match,
            "tools_requested": requested_names,
            "tools_run": completed,
            "unavailable_tools": unavailable,
            "failed_tools": failed,
            "timed_out_tools": timed_out,
            "full_history_verified_tools": history_tools,
            "scanner_results": results,
            "finding_summary": summary,
            "finding_count": summary["raw_total"],
            "material_finding_count": summary["material_total"],
            "review_required_finding_count": summary["review_required_total"],
            "excluded_test_only_finding_count": summary["excluded_test_only_total"],
            "evidence_summary": {
                "mode": "snapshot_bound_modern_scanner_worker",
                "repository": payload.get("repository"),
                "run_id": payload.get("run_id") or job.get("run_id") or "",
                "snapshot_id": payload.get("snapshot_id") or "",
                "snapshot_commit_sha": payload.get("snapshot_commit_sha") or "",
                "actual_commit_sha": actual_commit_sha,
                "snapshot_match": snapshot_match,
                "repo_size_bytes": repo_size,
                "execution_limit": dict(execution_limit),
                "tools_requested": len(requested_names),
                "tools_run": len(completed),
                "unavailable_tools": len(unavailable),
                "failed_tools": len(failed),
                "timed_out_tools": len(timed_out),
                "full_history_verified_tools": history_tools,
                "finding_summary": summary,
            },
            "unavailable_data_notes": unavailable_notes,
            "secret_redaction_applied": redaction_applied,
            "redaction_policy_applied": True,
            "retention_note": "Temporary snapshot-bound scan workspace was deleted after completion.",
            "human_review_required": True,
            "code_modification_allowed": False,
            "draft_pr_creation_allowed": False,
        }
    )
    if not _persist_snapshot_scan(job):
        return
    STORE.audit(
        "scanner.snapshot_completed",
        {
            "scan_id": scan_id,
            "status": job["status"],
            "snapshot_id": payload.get("snapshot_id") or "",
            "snapshot_commit_sha": payload.get("snapshot_commit_sha") or "",
            "actual_commit_sha": actual_commit_sha,
            "snapshot_match": snapshot_match,
            "tools_run": completed,
            "material_finding_count": summary["material_total"],
            "review_required_finding_count": summary["review_required_total"],
            "excluded_test_only_finding_count": summary["excluded_test_only_total"],
        },
        customer_id=customer_id,
        project_id=project_id,
    )


def _wake_requester_scan(job, payload, *, owned_proof_compiler=None):
    from nico.self_serve_candidate.scanner_dispatch import start_pending

    if job["status"] == "queued" and job["requester_execution"] == "pending":
        # Competing wakes claim one durable row inside the scheduled thread.
        execute = _run_snapshot_scan
        if owned_proof_compiler is not None:
            from functools import partial

            execute = partial(execute, owned_proof_compiler=owned_proof_compiler)
        threading.Thread(target=start_pending, args=(STORE.adapter, job, dict(payload), execute),
                         daemon=True).start()


def start_snapshot_scan(payload: dict[str, Any], *, worker_contract: dict | None = None,
                        cpp_contract: dict | None = None, requester_reservation: str | None = None,
                        expected_parent_scan_id: str | None = None, owned_proof_compiler=None) -> dict[str, Any]:
    if expected_parent_scan_id is not None and cpp_contract is None:
        raise ValueError("requester_native_parent_requires_contract")
    if owned_proof_compiler is not None:
        from nico.nico_owned_proof_compiler_v1 import OwnedProofCompiler
        from nico.self_serve_candidate.scanner_dispatch import scan_id as reserved_scan_id

        if (type(owned_proof_compiler) is not OwnedProofCompiler or requester_reservation is None
                or owned_proof_compiler.commission.assessment_id != payload.get("run_id")
                or owned_proof_compiler.commission.scan_id != reserved_scan_id(requester_reservation)):
            raise ValueError("owned_proof_commission_binding_invalid")
    if worker_contract is not None and cpp_contract is not None:
        raise ValueError('mutually_exclusive_worker_profiles')
    if not payload.get("authorized"):
        return {"status": "blocked", "error": "Explicit authorization is required before snapshot-bound scanner execution."}
    if requester_reservation is not None and (worker_contract is not None or cpp_contract is not None):
        raise ValueError("requester_ordinary_scan_profile_mismatch")
    from nico.assessment_cpp_production_selection import requester_native_context

    requester_parent = requester_reservation is not None or (
        cpp_contract is not None and requester_native_context(payload)
    )
    if requester_parent:
        # Parent only. The separately bound child still receives only Cppcheck.
        payload = {**payload, "tools": list(REQUESTER_PARENT_ANALYZERS)}
    repository = str(payload.get("repository") or "")
    commit_sha = str(payload.get("snapshot_commit_sha") or "").lower()
    snapshot_id = str(payload.get("snapshot_id") or "")
    if not repository:
        return {"status": "blocked", "error": "repository is required."}
    if not snapshot_id or not _COMMIT_SHA_RE.fullmatch(commit_sha):
        return {"status": "blocked", "error": "A captured repository snapshot ID and full commit SHA are required."}
    if not str(payload.get("authorized_by") or "").strip() or str(payload.get("authorized_by")).strip().lower() == "unspecified":
        return {"status": "blocked", "error": "authorized_by is required."}
    if not str(payload.get("authorization_scope") or "").strip():
        return {"status": "blocked", "error": "authorization_scope is required."}
    # Repeated intake in another process must not replace a cleanup-blocked scan
    # with a fresh scan ID for the same assessment/source/tenant.
    previous = _cleanup_control(payload)
    if previous is not None:
        return {'status': 'blocked', 'code': 'worker_cleanup_unconfirmed',
                'scan_id': previous['blocked_scan_id'], 'retryable': False,
                'automatic_resume': False, 'human_review_required': True,
                'client_delivery_allowed': False}
    from nico.hosted_provider_comprehensive_runtime_v1 import _clone_spec

    try:
        hosted_provider = _clone_spec(repository) is not None
    except ValueError as exc:
        return {"status": "blocked", "error": str(exc)}
    if hosted_provider:
        provider_access_mode = str(payload.get("provider_access_mode") or "")
        provider_credential_used = payload.get("provider_credential_used")
        if (
            provider_access_mode not in {"anonymous_public", "authenticated_read_only"}
            or not isinstance(provider_credential_used, bool)
            or provider_credential_used is not (provider_access_mode == "authenticated_read_only")
        ):
            return {
                "status": "blocked",
                "error": "Hosted provider scanner access truth is missing or inconsistent.",
            }
    else:
        try:
            base.safe_repo_url(repository)
        except ValueError as exc:
            return {"status": "blocked", "error": str(exc)}

    if (worker_contract is not None or cpp_contract is not None) and (
        payload.get("provider_access_mode") != "anonymous_public"
        or payload.get("provider_credential_used") is not False
    ):
        return {"status": "blocked", "error": "The worker profile requires explicit anonymous source access."}
    scan_id = f"scan_snapshot_{uuid4().hex[:16]}"
    job = {
        "scan_id": scan_id,
        "run_id": payload.get("run_id") or "",
        "customer_id": payload.get("customer_id") or "default_customer",
        "project_id": payload.get("project_id") or "default_project",
        "repository": repository,
        "snapshot_id": snapshot_id,
        "snapshot_commit_sha": commit_sha,
        "provider_access_mode": (
            str(payload.get("provider_access_mode") or "")
        ),
        "provider_credential_used": (
            payload.get("provider_credential_used") is True
        ),
        "actual_commit_sha": "",
        "snapshot_match": False,
        "status": "queued",
        "current_stage": "queued",
        "progress_percent": 2,
        "created_at": base.now_iso(),
        "updated_at": base.now_iso(),
        "authorized_by": payload.get("authorized_by"),
        "authorization_scope": payload.get("authorization_scope"),
        "code_modification_allowed": False,
        "draft_pr_creation_allowed": False,
        "tools_requested": _requested_tool_names(payload),
        "tools_run": [],
        "unavailable_tools": [],
        "failed_tools": [],
        "timed_out_tools": [],
        "full_history_verified_tools": [],
        "finding_summary": {
            "raw_total": 0,
            "material_total": 0,
            "review_required_total": 0,
            "approved_or_nonblocking_total": 0,
            "excluded_test_only_total": 0,
            "by_tool": {},
            "by_category": {},
        },
        "max_repo_bytes": base.MAX_REPO_BYTES,
        "human_review_required": True,
    }
    if requester_parent:
        if payload.get("provider_access_mode") != "anonymous_public" or payload.get("provider_credential_used") is not False:
            raise ValueError("requester_scanner_access_unverified")
        job["requester_source"] = payload["requester_source"]
    if requester_reservation is not None:
        from nico.self_serve_candidate.scanner_dispatch import reserve

        job = reserve(STORE.adapter, job, requester_reservation)
        _wake_requester_scan(job, payload, owned_proof_compiler=owned_proof_compiler)
        return job
    if worker_contract is not None:
        # Internal profile selection only. Public payload fields cannot
        # choose a contract or cause a serving process to execute assessed code.
        from nico.assessment_worker_receipts import enqueue_snapshot_scan
        job = enqueue_snapshot_scan(job, worker_contract, STORE.adapter)
        base.SCAN_JOBS[job["scan_id"]] = job
        return job
    created = True
    if cpp_contract is not None:
        from nico.assessment_cpp_integration import enqueue_cpp_child
        job, created = enqueue_cpp_child(job, cpp_contract, STORE.adapter, expected_parent_scan_id=expected_parent_scan_id)
        scan_id = job['scan_id']
    else:
        STORE.put("scanner_runs", scan_id, job)
    if created:
        base.SCAN_JOBS[scan_id] = job
        STORE.audit(
            "scanner.snapshot_queued",
            {
                "scan_id": scan_id,
                "run_id": job.get("run_id"),
                "repository": repository,
                "snapshot_id": snapshot_id,
                "snapshot_commit_sha": commit_sha,
                "tools_requested": job["tools_requested"],
            },
            customer_id=job["customer_id"],
            project_id=job["project_id"],
        )
    if job.get('requester_execution'):
        _wake_requester_scan(job, payload)
        return base.get_scan(scan_id)
    if not created:
        return base.get_scan(scan_id)
    thread_options = {'kwargs': {'execution_record': deepcopy(job)}} if job.get('cpp_worker_child') else {}
    threading.Thread(target=_run_snapshot_scan, args=(scan_id, dict(payload)), daemon=True, **thread_options).start()
    return job


__all__ = [
    "clone_repository_at_snapshot",
    "start_snapshot_scan",
]
