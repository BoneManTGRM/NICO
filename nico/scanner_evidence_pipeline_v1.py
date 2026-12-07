from __future__ import annotations

import csv
from dataclasses import replace
import gzip
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

from nico.scanner_tool_runners import (
    ScannerToolSpec,
    TOOL_SPECS,
    ProjectCommandPreparation,
    _node_env,
    normalize_scanner_worker_artifact,
    prepare_project_commands,
    project_commands_allowed,
    redact_payload,
    redact_text,
    resolve_node_project_dir,
)
from nico.worker_execution import WorkerCommandResult, WorkerLimits, WorkerWorkspace, run_command

VERSION = "nico.scanner_evidence_pipeline.v1"
_PATCH_MARKER = "_nico_scanner_evidence_pipeline_v1"
REQUIRED_EVIDENCE_TOOLS = (
    "pip-audit",
    "npm-audit",
    "osv-scanner",
    "bandit",
    "semgrep",
    "eslint",
    "typescript",
    "gitleaks",
    "trufflehog",
)
GENERATED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    ".next",
    "dist",
    "build",
    "coverage_html",
    "__pycache__",
}
MAX_PARSE_BYTES = int(os.getenv("NICO_MAX_SCANNER_PARSE_BYTES", str(256 * 1024 * 1024)))
DEFAULT_RAW_ROOT = os.getenv("NICO_SCANNER_RAW_ARTIFACT_ROOT", str(Path(tempfile.gettempdir()) / "nico-scanner-artifacts"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _runner_kwargs(runner: Callable[..., WorkerCommandResult], **kwargs: Any) -> dict[str, Any]:
    try:
        parameters = inspect.signature(runner).parameters
    except (TypeError, ValueError):
        return kwargs
    accepts_kwargs = any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values())
    if accepts_kwargs:
        return kwargs
    return {key: value for key, value in kwargs.items() if key in parameters}


def _run(
    runner: Callable[..., WorkerCommandResult],
    command: tuple[str, ...],
    *,
    cwd: Path,
    limits: WorkerLimits,
    stdout_path: Path,
    extra_env: dict[str, str] | None = None,
) -> WorkerCommandResult:
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    kwargs = _runner_kwargs(
        runner,
        cwd=cwd,
        limits=limits,
        stdout_path=stdout_path,
        extra_env=extra_env or {},
    )
    from nico.scanner_execution_receipt_v1 import input_snapshot, invocation_receipt

    observed_cwd = cwd if "cwd" in kwargs else None
    input_root = stdout_path.parent.parent
    before = input_snapshot(command, cwd, workspace_root=input_root) if observed_cwd else []
    result = runner(command, **kwargs)
    # The runner may add immutable-HEAD flags. Record returned executed argv,
    # rather than the shorter intent passed to that delegate.
    after = input_snapshot(result.args, cwd, workspace_root=input_root) if observed_cwd else []
    result = replace(result, scanner_execution_receipt=invocation_receipt(
        result.args, cwd=observed_cwd, before=before, after=after,
        returncode=result.returncode, timed_out=result.timed_out,
    ) if result.execution_observed else None)
    if not stdout_path.exists():
        stdout_path.write_text(result.stdout or "", encoding="utf-8", errors="replace")
    return result


def _read_report_bytes(path: Path) -> tuple[bytes, bool]:
    # Bound the actual read, not only a racy stat-before-read check. Retain a
    # prefix as explicitly partial evidence if an older/alternate writer exceeds it.
    if type(MAX_PARSE_BYTES) is not int or MAX_PARSE_BYTES <= 0:
        raise ValueError('native report read limit must be a positive integer')
    with path.open('rb') as handle:
        raw = handle.read(MAX_PARSE_BYTES + 1)
    return raw[:MAX_PARSE_BYTES], len(raw) > MAX_PARSE_BYTES


def _read_text(path: Path, *, errors: str = 'replace') -> str:
    if not path.exists():
        return ''
    raw, truncated = _read_report_bytes(path)
    if truncated:
        raise ValueError('native report exceeds bounded read limit')
    return raw.decode('utf-8', errors=errors)


def _read_json(path: Path) -> tuple[Any, str]:
    try:
        raw, truncated = _read_report_bytes(path)
        if truncated:
            return None, f'scanner output exceeded the bounded parse limit of {MAX_PARSE_BYTES} bytes'
        return json.loads(raw.decode('utf-8', errors='replace')), ''
    except OSError:
        return None, 'scanner output file is unavailable'
    except json.JSONDecodeError as exc:
        return None, f'scanner JSON output could not be parsed: line {exc.lineno} column {exc.colno}'


def _raw_blob(tool: str, path: Path, raw_format: str) -> dict[str, Any]:
    present = path.exists() and path.is_file()
    raw, truncated = _read_report_bytes(path) if present else (b"", False)
    redacted = redact_text(raw.decode("utf-8", errors="replace")).encode("utf-8")
    compressed = gzip.compress(redacted, compresslevel=6, mtime=0)
    return {
        "tool": tool,
        "filename": f"{tool}.{raw_format}.gz".replace("/", "_"),
        "raw_format": raw_format,
        "present": present,
        "source_bytes": len(raw) if not truncated else None,
        "source_bytes_lower_bound": len(raw) + int(truncated),
        "capture_truncated": truncated,
        "retained_bytes": len(redacted),
        "gzip_bytes": len(compressed),
        "sha256": _sha256(redacted),
        "gzip_sha256": _sha256(compressed),
        # Hex is intentionally used for the short-lived transport object. The
        # package-wide secret redactor cannot mutate hexadecimal text, so the
        # checksum remains stable until the outer worker persists the gzip.
        "gzip_hex": compressed.hex(),
        "redacted": True,
    }


def _normalize_value(value: Any, workspace: WorkerWorkspace) -> Any:
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        ignored_keys = {
            "generated_at", "started_at", "finished_at", "duration_seconds",
            "elapsed", "elapsed_seconds", "run_id", "timestamp", "scan_time",
            "scan_start", "scan_end", "profiling_times",
        }
        volatile_path_keys = {"repository_local_path"}
        for key, item in sorted(value.items(), key=lambda pair: str(pair[0])):
            text_key = str(key)
            lower_key = text_key.lower()
            if lower_key in ignored_keys:
                continue
            if lower_key in volatile_path_keys:
                normalized[text_key] = "<scanner-temp>"
            else:
                normalized[text_key] = _normalize_value(item, workspace)
        return normalized
    if isinstance(value, list):
        normalized = [_normalize_value(item, workspace) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True, default=str))
    if isinstance(value, str):
        text = value.replace(str(workspace.root), "<workspace>").replace(str(workspace.repo_dir), "<repo>")
        return text
    return value

def _deterministic_fingerprint(payload: dict[str, Any], workspace: WorkerWorkspace) -> str:
    canonical = _normalize_value(
        {
            "tool": payload.get("tool"),
            "status": payload.get("status"),
            "returncode": payload.get("returncode"),
            "findings": payload.get("findings") or [],
            "full_history_verified": payload.get("full_history_verified"),
            "output_capture_complete": payload.get("output_capture_complete"),
        },
        workspace,
    )
    return _sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))


def _scanner_version(tool_name: str, executable: str, cwd: Path) -> str:
    command = (executable, "version") if tool_name == "gitleaks" else (executable, "--version")
    try:
        result = run_command(command, cwd=cwd, limits=WorkerLimits(20, 4_000))
    except Exception:
        return "unavailable"
    text = (result.stdout or result.stderr or "").strip().splitlines()
    return redact_text(text[0])[:500] if text else "unavailable"


def _tool_payload(
    spec: ScannerToolSpec,
    result: WorkerCommandResult,
    *,
    findings: list[Any],
    capture_complete: bool,
    reason: str,
    raw_blob: dict[str, Any],
    execution_source: str,
    workspace: WorkerWorkspace,
    valid_returncodes: Iterable[int] | None = None,
    full_history_verified: bool = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from nico.scanner_execution_receipt_v1 import native_coverage_observation, safe_argv

    valid = set(valid_returncodes or spec.valid_returncodes)
    if result.output_limit_exceeded or not result.execution_observed or raw_blob.get("capture_truncated"):
        capture_complete = False
        reason = 'scanner_output_byte_limit_exceeded' if result.output_limit_exceeded else 'native_report_read_limit_exceeded' if raw_blob.get('capture_truncated') else 'scanner_suite_deadline_exhausted_before_launch'
    if not result.execution_observed:
        status = "unavailable"
    elif result.timed_out:
        status = "timeout"
        reason = reason or f"{spec.name} exceeded its {spec.timeout_seconds}-second timeout."
    elif result.returncode not in valid:
        status = "failed"
        reason = reason or redact_text(result.stderr or result.stdout or f"unexpected return code {result.returncode}")[:4000]
    elif not capture_complete:
        status = "failed"
        reason = reason or "scanner output could not be captured and parsed completely"
    elif spec.scans_git_history and not full_history_verified:
        status = "failed"
        reason = reason or "full git history was not verified for the secret scanner"
    else:
        status = "completed"
        reason = ""
    payload: dict[str, Any] = {
        "tool": spec.name,
        "status": status,
        "category": spec.category,
        "returncode": result.returncode,
        "returncode_valid": result.returncode in valid,
        "timed_out": result.timed_out,
        "output_truncated": result.output_truncated,
        "output_limit_exceeded": result.output_limit_exceeded,
        "output_capture_complete": capture_complete,
        "stdout_bytes": result.stdout_bytes,
        "stderr_bytes": result.stderr_bytes,
        "command_intent": " ".join(safe_argv(result.args)["argv"][:10]),
        "command_intent_scope": "abbreviated_redacted_preview; use scanner_execution_receipt for full argv",
        "scanner_execution_receipt": result.scanner_execution_receipt,
        "coverage_evidence": native_coverage_observation(spec.name, raw_blob),
        "scanner_tool_version": (extra["scanner_tool_version"] if extra and extra.get("scanner_tool_version") else _scanner_version(spec.name, str(result.args[0]), workspace.repo_dir)),
        "findings": findings,
        "findings_count": len(findings),
        "stderr": redact_text(result.stderr or "")[:4000],
        "reason": reason,
        "failure_or_unavailable_reason": reason,
        "execution_source": execution_source,
        "execution_observed_for_this_report": result.execution_observed,
        "current_run": True,
        "verified_for_this_report": status == "completed",
        "scans_git_history": spec.scans_git_history,
        "full_history_verified": full_history_verified if spec.scans_git_history else False,
        "raw_artifact_capture_complete": bool(raw_blob.get("present")) and bool(raw_blob.get("sha256")) and not raw_blob.get("capture_truncated", False) and not result.output_limit_exceeded,
        "raw_artifact_sha256": raw_blob.get("sha256"),
        "raw_artifact_format": raw_blob.get("raw_format"),
        "raw_artifact_bytes": raw_blob.get("retained_bytes"),
    }
    if extra:
        payload.update(extra)
    payload["deterministic_fingerprint"] = _deterministic_fingerprint(payload, workspace)
    safe_payload = redact_payload(payload)
    safe_payload["artifact_hash"] = _sha256(
        json.dumps(safe_payload, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    )
    safe_payload["_raw_artifact_blob"] = raw_blob
    return safe_payload


def _unavailable(spec: ScannerToolSpec, reason: str, *, source: str) -> dict[str, Any]:
    return {
        "tool": spec.name,
        "status": "unavailable",
        "category": spec.category,
        "reason": reason,
        "failure_or_unavailable_reason": reason,
        "findings": [],
        "findings_count": 0,
        "execution_source": source,
        # This path supplies no retained analyzer command result or receipt.
        "execution_observed_for_this_report": False,
        "current_run": True,
        "verified_for_this_report": False,
        "raw_artifact_capture_complete": False,
        "scans_git_history": spec.scans_git_history,
        "full_history_verified": False,
    }


def _requirements(repo_dir: Path) -> Path | None:
    direct = repo_dir / "requirements.txt"
    if direct.exists():
        return direct
    for path in repo_dir.glob("**/requirements.txt"):
        if not any(part in GENERATED_DIRS for part in path.relative_to(repo_dir).parts):
            return path
    return None


def _lockfile_dirs(repo_dir: Path) -> list[Path]:
    directories: list[Path] = []
    for lockfile in repo_dir.glob("**/package-lock.json"):
        relative = lockfile.relative_to(repo_dir)
        if any(part in GENERATED_DIRS for part in relative.parts):
            continue
        if (lockfile.parent / "package.json").exists() and lockfile.parent not in directories:
            directories.append(lockfile.parent)
    return sorted(directories)


def _npm_findings(payload: Any) -> list[Any]:
    findings: list[Any] = []
    if not isinstance(payload, dict):
        return findings
    vulnerabilities = payload.get("vulnerabilities")
    if isinstance(vulnerabilities, dict):
        for package, value in vulnerabilities.items():
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("package", package)
                findings.append(item)
    return findings


def _pip_findings(payload: Any) -> list[Any]:
    findings: list[Any] = []
    if not isinstance(payload, dict):
        return findings
    for dependency in payload.get("dependencies") or []:
        if not isinstance(dependency, dict):
            continue
        for vulnerability in dependency.get("vulns") or []:
            if isinstance(vulnerability, dict):
                item = dict(vulnerability)
                item.setdefault("package", dependency.get("name"))
                item.setdefault("installed_version", dependency.get("version"))
                findings.append(item)
    return findings


def _walk_vulnerabilities(value: Any, findings: list[dict[str, Any]]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"vulnerabilities", "vulns"} and isinstance(item, list):
                findings.extend(entry for entry in item if isinstance(entry, dict))
            else:
                _walk_vulnerabilities(item, findings)
    elif isinstance(value, list):
        for item in value:
            _walk_vulnerabilities(item, findings)


def _osv_findings(payload: Any) -> list[Any]:
    findings: list[dict[str, Any]] = []
    _walk_vulnerabilities(payload, findings)
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in findings:
        marker = json.dumps(item, sort_keys=True, default=str)
        if marker not in seen:
            seen.add(marker)
            unique.append(item)
    return unique


def _run_pip_audit(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    requirements = _requirements(workspace.repo_dir)
    binary = shutil.which("pip-audit")
    if requirements is None:
        return _unavailable(spec, "requirements.txt was not found.", source="canonical_pip_audit")
    if binary is None:
        return _unavailable(spec, "pip-audit is not installed in the worker image.", source="canonical_pip_audit")
    raw = workspace.root / "scanner-raw" / "pip-audit.json"
    command = (binary, "-r", str(requirements), "-f", "json")
    result = _run(runner, command, cwd=workspace.repo_dir, limits=WorkerLimits(spec.timeout_seconds, spec.max_output_chars), stdout_path=raw)
    payload, parse_reason = _read_json(raw)
    blob = _raw_blob(spec.name, raw, "json")
    return _tool_payload(spec, result, findings=_pip_findings(payload), capture_complete=payload is not None, reason=parse_reason, raw_blob=blob, execution_source="canonical_pip_audit", workspace=workspace, valid_returncodes={0, 1})


def _run_npm_audit(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    binary = shutil.which("npm")
    directories = _lockfile_dirs(workspace.repo_dir)
    if binary is None:
        return _unavailable(spec, "npm is not installed in the worker image.", source="canonical_npm_audit")
    if not directories:
        return _unavailable(spec, "No package-lock.json with an adjacent package.json was found.", source="canonical_npm_audit")
    runs: list[dict[str, Any]] = []
    invocation_receipts: list[dict[str, Any]] = []
    findings: list[Any] = []
    valid = True
    last_result = WorkerCommandResult(args=(binary,), returncode=0, stdout="", stderr="")
    for index, directory in enumerate(directories, start=1):
        raw = workspace.root / "scanner-raw" / f"npm-audit-{index}.json"
        command = (binary, "audit", "--json", "--package-lock-only", "--ignore-scripts")
        result = _run(runner, command, cwd=directory, limits=WorkerLimits(spec.timeout_seconds, spec.max_output_chars), stdout_path=raw)
        last_result = result
        invocation_receipts.append(result.scanner_execution_receipt)
        payload, reason = _read_json(raw)
        valid = valid and payload is not None and result.returncode in {0, 1} and not result.timed_out
        findings.extend(_npm_findings(payload))
        runs.append({"directory": str(directory.relative_to(workspace.repo_dir)), "returncode": result.returncode, "payload": payload, "reason": reason})
    combined = workspace.root / "scanner-raw" / "npm-audit.json"
    combined.write_text(json.dumps({"runs": runs}, indent=2, sort_keys=True), encoding="utf-8")
    blob = _raw_blob(spec.name, combined, "json")
    return _tool_payload(spec, last_result, findings=findings, capture_complete=valid, reason="" if valid else "one or more npm audit runs did not return complete JSON", raw_blob=blob, execution_source="canonical_npm_audit", workspace=workspace, valid_returncodes={0, 1}, extra={"lockfile_count_checked": len(directories), "scanner_invocation_receipts": invocation_receipts})


def _osv_schema_error(payload: Any) -> str:
    """Validate the native source-scan envelope before granting execution credit.

    Pinned OSV 2.3.8 models/results.go emits a results array (including [] for
    zero findings), with source/package objects. Arbitrary parseable JSON is
    not scanner evidence. Optional advisory fields remain forward compatible.
    """
    prefix = "OSV JSON schema invalid: "
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return prefix + "results must be an array in a native result object"
    if payload.get("error") or payload.get("errors"):
        return prefix + "output contains an execution error"
    for source_result in payload["results"]:
        if not isinstance(source_result, dict):
            return prefix + "source result must be an object"
        source = source_result.get("source")
        if not isinstance(source, dict) or not all(
            isinstance(source.get(key), str) and source[key].strip() for key in ("path", "type")
        ):
            return prefix + "source path and type are missing or malformed"
        packages = source_result.get("packages")
        if not isinstance(packages, list):
            return prefix + "packages must be an array"
        for package_result in packages:
            if not isinstance(package_result, dict):
                return prefix + "package result must be an object"
            package = package_result.get("package")
            if not isinstance(package, dict) or not all(
                isinstance(package.get(key), str) for key in ("name", "version", "ecosystem")
            ):
                return prefix + "package identity is missing or malformed"
            vulnerabilities = package_result.get("vulnerabilities", [])
            if not isinstance(vulnerabilities, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip()
                for item in vulnerabilities
            ):
                return prefix + "vulnerability records are malformed"
    return ""


def _run_osv(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    from nico.scanner_package_inventory_v1 import inspect_package_sources, justified_no_packages
    commit = _git_text(workspace, "rev-parse", "HEAD").lower()
    inventory = workspace.package_input_inventory
    if inventory is None:
        inventory = inspect_package_sources(workspace.repo_dir, commit)
    binary = shutil.which("osv-scanner")
    if binary is None:
        return _unavailable(spec, "osv-scanner is not installed in the worker image.", source="canonical_osv_scanner")
    attempts = (
        (binary, "scan", "source", "-r", "--format", "json", "."),
        (binary, "--format", "json", "."),
    )
    failure_reasons: list[str] = []
    invocation_receipts: list[dict[str, Any]] = []
    last_result = WorkerCommandResult(args=(binary,), returncode=127, stdout="", stderr="")
    last_raw = workspace.root / "scanner-raw" / "osv-scanner.json"
    for index, command in enumerate(attempts, start=1):
        raw = workspace.root / "scanner-raw" / f"osv-scanner-attempt-{index}.json"
        result = _run(runner, command, cwd=workspace.repo_dir, limits=WorkerLimits(spec.timeout_seconds, spec.max_output_chars), stdout_path=raw)
        last_result, last_raw = result, raw
        invocation_receipts.append(result.scanner_execution_receipt)
        payload, reason = _read_json(raw)
        if result.returncode == 128 and not result.timed_out and not result.output_truncated:
            no_sources = "no package sources found" in (result.stderr or "").casefold()
            if no_sources and justified_no_packages(inventory, commit):
                # OSV emits no native JSON for exit 128. Retain its actual
                # diagnostic plus independent inventory, not a fake clean scan.
                reason = (
                    "No declared package source exists in the completely inspected snapshot; "
                    "OSV dependency matching is not applicable to the supplied evidence. "
                    "Undeclared dependencies were not assessed."
                )
                diagnostic = workspace.root / "scanner-raw" / "osv-scanner-applicability.json"
                diagnostic.write_text(json.dumps({
                    "schema": "nico.osv-applicability-observation.v1",
                    "native_exit_code": result.returncode,
                    "native_stdout": _read_text(raw),
                    "native_stderr": result.stderr,
                    "native_json_output": False,
                    "inventory": inventory,
                }, sort_keys=True), encoding="utf-8")
                blob = _raw_blob(spec.name, diagnostic, "json")
                output = _tool_payload(spec, result, findings=[], capture_complete=True,
                    reason=reason, raw_blob=blob, execution_source="osv_observed_no_package_sources",
                    workspace=workspace, valid_returncodes={0, 1}, extra={"scanner_invocation_receipts": invocation_receipts})
                output.update({
                    "status": "not_applicable", "applicable": False, "evidence_required": False,
                    "verified_for_this_report": False, "completed": False, "verified": False,
                    "reason": reason, "failure_or_unavailable_reason": "",
                    "applicability_reason": reason, "applicability_evidence": inventory,
                    "native_json_output": False, "no_vulnerabilities_claimed": False,
                })
                return output
            reason = (
                "OSV reported no package sources (exit 128), but dependency declarations "
                "exist or the snapshot inventory is incomplete; dependency coverage remains unverified."
            )
            blob = _raw_blob(spec.name, raw, "json")
            return _tool_payload(spec, result, findings=[], capture_complete=False, reason=reason,
                raw_blob=blob, execution_source="osv_no_package_sources_unverified", workspace=workspace,
                valid_returncodes={0, 1}, extra={"applicability_evidence": inventory, "scanner_invocation_receipts": invocation_receipts})
        schema_error = _osv_schema_error(payload) if not reason else ""
        if schema_error:
            # A successful CLI invocation with malformed native output is an
            # evidence failure, not a reason to retry the legacy CLI and hide it.
            blob = _raw_blob(spec.name, raw, "json")
            return _tool_payload(spec, result, findings=[], capture_complete=False,
                reason=schema_error, raw_blob=blob, execution_source="canonical_osv_scanner",
                workspace=workspace, valid_returncodes={0, 1},
                extra={"scanner_invocation_receipts": invocation_receipts})
        if payload is not None and result.returncode in {0, 1} and not result.timed_out:
            canonical = workspace.root / "scanner-raw" / "osv-scanner.json"
            shutil.copyfile(raw, canonical)
            blob = _raw_blob(spec.name, canonical, "json")
            return _tool_payload(spec, result, findings=_osv_findings(payload), capture_complete=True, reason="", raw_blob=blob, execution_source=f"canonical_osv_scanner_v{index}", workspace=workspace, valid_returncodes={0, 1}, extra={"command_variant": index, "scanner_invocation_receipts": invocation_receipts})
        failure_reasons.append(reason or redact_text(result.stderr or result.stdout or f"exit {result.returncode}")[:1000])
    blob = _raw_blob(spec.name, last_raw, "json")
    return _tool_payload(spec, last_result, findings=[], capture_complete=False, reason="; ".join(failure_reasons), raw_blob=blob, execution_source="canonical_osv_scanner", workspace=workspace, valid_returncodes={0, 1}, extra={"scanner_invocation_receipts": invocation_receipts})


def _run_bandit(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    binary = shutil.which("bandit")
    if binary is None:
        return _unavailable(spec, "bandit is not installed in the worker image.", source="canonical_bandit_csv")
    raw = workspace.root / "scanner-raw" / "bandit.csv"
    raw.parent.mkdir(parents=True, exist_ok=True)
    log = workspace.root / "scanner-output" / "bandit.log"
    command = (binary, "-r", ".", "-f", "csv", "-o", str(raw), "-x", ",".join(sorted(GENERATED_DIRS)))
    result = _run(runner, command, cwd=workspace.repo_dir, limits=WorkerLimits(spec.timeout_seconds, max(spec.max_output_chars, 4_000_000), native_report_flag="-o"), stdout_path=log)
    findings: list[dict[str, Any]] = []
    reason = ""
    capture_complete = raw.exists()
    if raw.exists():
        try:
            with io.StringIO(_read_text(raw), newline="") as handle:
                reader = csv.DictReader(handle)
                required_columns = {"filename", "line_number", "issue_severity", "issue_confidence", "test_id"}
                if not required_columns.issubset(set(reader.fieldnames or [])):
                    raise csv.Error("Bandit CSV header is incomplete")
                for row in reader:
                    item = dict(row)
                    if item.get("line_number"):
                        try:
                            item["line_number"] = int(str(item["line_number"]))
                        except ValueError:
                            pass
                    findings.append(item)
        except (OSError, csv.Error, ValueError) as exc:
            capture_complete = False
            reason = f"Bandit CSV output could not be parsed: {type(exc).__name__}"
    else:
        reason = "Bandit did not create its complete CSV report."
    blob = _raw_blob(spec.name, raw if raw.exists() else log, "csv")
    return _tool_payload(spec, result, findings=findings, capture_complete=capture_complete, reason=reason, raw_blob=blob, execution_source="canonical_bandit_csv", workspace=workspace, valid_returncodes={0, 1}, extra={"compact_complete_result": True})


def _semgrep_config(workspace: WorkerWorkspace) -> Path:
    config = workspace.root / "nico-semgrep-standard.yml"
    from nico.scanner_execution_receipt_v1 import write_generated_config

    write_generated_config(config,
        """rules:
  - id: nico.python.eval
    message: Dynamic eval execution requires security review.
    severity: ERROR
    languages: [python]
    pattern: eval(...)
  - id: nico.python.exec
    message: Dynamic exec execution requires security review.
    severity: ERROR
    languages: [python]
    pattern: exec(...)
  - id: nico.python.subprocess-shell
    message: subprocess with shell=True requires injection review.
    severity: ERROR
    languages: [python]
    pattern: subprocess.$FUNC(..., shell=True, ...)
  - id: nico.python.requests-no-verify
    message: TLS verification is disabled.
    severity: ERROR
    languages: [python]
    pattern: requests.$METHOD(..., verify=False, ...)
  - id: nico.javascript.eval
    message: Dynamic eval execution requires security review.
    severity: ERROR
    languages: [javascript, typescript]
    pattern: eval(...)
  - id: nico.javascript.new-function
    message: Dynamic Function construction requires security review.
    severity: ERROR
    languages: [javascript, typescript]
    pattern: new Function(...)
""",
        encoding="utf-8",
    )
    return config


def _run_semgrep(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    binary = shutil.which("semgrep")
    if binary is None:
        return _unavailable(spec, "semgrep is not installed in the worker image.", source="canonical_semgrep")
    raw = workspace.root / "scanner-raw" / "semgrep.json"
    config = _semgrep_config(workspace)
    command = (binary, "scan", "--config", str(config), "--json", "--jobs", "1", "--max-memory", "1536", "--timeout", "30", "--timeout-threshold", "5", "--exclude", "node_modules", "--exclude", ".next", "--exclude", "dist", "--exclude", "build", ".")
    result = _run(runner, command, cwd=workspace.repo_dir, limits=WorkerLimits(spec.timeout_seconds, max(spec.max_output_chars, 8_000_000)), stdout_path=raw, extra_env={"SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0"})
    payload, reason = _read_json(raw)
    findings = payload.get("results") if isinstance(payload, dict) and isinstance(payload.get("results"), list) else []
    errors = payload.get("errors") if isinstance(payload, dict) and isinstance(payload.get("errors"), list) else []
    capture_complete = payload is not None and not any(str(item.get("level") or "").lower() == "error" for item in errors if isinstance(item, dict))
    blob = _raw_blob(spec.name, raw, "json")
    return _tool_payload(spec, result, findings=findings, capture_complete=capture_complete, reason=reason or ("Semgrep reported execution errors." if not capture_complete else ""), raw_blob=blob, execution_source="nico_standard_semgrep_profile", workspace=workspace, valid_returncodes={0, 1}, extra={"scanner_error_count": len(errors), "generated_config_sha256": _sha256(config.read_bytes()), "configured_rule_count": 6})


def _javascript_source_targets(project_dir: Path) -> tuple[str, ...]:
    supported = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}
    excluded = {".git", "node_modules", ".next", "dist", "build", "coverage"}
    for _, directories, files in os.walk(project_dir):
        directories[:] = sorted(name for name in directories if name not in excluded)
        if any(Path(name).suffix in supported for name in files):
            return (".",)
    return ()


def _supported_web_files(web_dir: Path) -> bool:
    return bool(_javascript_source_targets(web_dir))


def _node_module_path(name: str, web_dir: Path) -> Path | None:
    configured = str(os.getenv("NICO_ESLINT_MODULE_ROOT") or "").strip()
    roots = [Path(configured)] if configured else []
    roots.extend(Path(value) for value in os.getenv("NODE_PATH", "").split(os.pathsep) if value)
    roots.append(web_dir / "node_modules")
    seen: set[str] = set()
    for root in roots:
        marker = str(root)
        if marker in seen:
            continue
        seen.add(marker)
        candidate = root / Path(*name.split("/"))
        if candidate.is_dir() and (candidate / "package.json").is_file():
            return candidate.resolve()
    return None


def _node_module_entry(name: str, web_dir: Path) -> Path | None:
    configured = str(os.getenv("NICO_ESLINT_PARSER_ENTRY") or "").strip()
    if configured:
        entry = Path(configured)
        if entry.is_file():
            return entry.resolve()
    module = _node_module_path(name, web_dir)
    if module is None:
        return None
    try:
        package = json.loads((module / "package.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        package = {}
    for relative in (package.get("main"), "dist/index.js", "index.js"):
        if not relative:
            continue
        candidate = module / str(relative)
        if candidate.is_file():
            return candidate.resolve()
    return None


def _eslint_config(workspace: WorkerWorkspace, web_dir: Path) -> tuple[Path | None, str]:
    parser_entry = _node_module_entry("@typescript-eslint/parser", web_dir)
    if parser_entry is None:
        return None, "The NICO standard ESLint profile requires a resolvable @typescript-eslint/parser entry point."
    config = workspace.root / "nico-eslint.config.cjs"
    from nico.scanner_execution_receipt_v1 import write_generated_config

    write_generated_config(config,
        "const tsParser = require(" + json.dumps(str(parser_entry)) + ");\n"
        "module.exports = [\n"
        "  { ignores: ['**/node_modules/**','**/.next/**','**/dist/**','**/build/**'] },\n"
        "  { files: ['**/*.{js,jsx,mjs,cjs}'], languageOptions: { ecmaVersion: 'latest', sourceType: 'module', parserOptions: { ecmaFeatures: { jsx: true } } }, rules: { 'no-constant-condition': 'error', 'no-dupe-keys': 'error', 'no-func-assign': 'error', 'no-import-assign': 'error', 'no-unreachable': 'error', 'valid-typeof': 'error' } },\n"
        "  { files: ['**/*.{ts,tsx}'], languageOptions: { parser: tsParser, parserOptions: { ecmaVersion: 'latest', sourceType: 'module', ecmaFeatures: { jsx: true } } }, rules: { 'no-constant-condition': 'error', 'no-dupe-class-members': 'error', 'no-fallthrough': 'error', 'no-self-assign': 'error', 'no-unreachable': 'error', 'no-undef': 'off', 'no-unused-vars': 'off' } }\n"
        "];\n",
        encoding="utf-8",
    )
    return config, ""


def _run_eslint(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult], preparation: ProjectCommandPreparation | None) -> dict[str, Any]:
    if workspace.requester_assessment is not None or not project_commands_allowed():
        from nico.trusted_global_eslint_v1 import run_global_static_eslint
        return run_global_static_eslint(spec, workspace, runner)
    web_dir = preparation.web_dir if preparation is not None else workspace.repo_dir
    source_targets = _javascript_source_targets(web_dir)
    project_label = web_dir.relative_to(workspace.repo_dir).as_posix() or "."
    if not source_targets:
        return _unavailable(spec, f"No supported JavaScript or TypeScript source files were found in {project_label}.", source="canonical_eslint")
    binary = shutil.which("eslint") or str(web_dir / "node_modules" / ".bin" / "eslint")
    if not Path(binary).exists() and shutil.which(binary) is None:
        return _unavailable(spec, "eslint is not installed in the worker image.", source="canonical_eslint")
    config, config_reason = _eslint_config(workspace, web_dir)
    if config is None:
        return _unavailable(spec, config_reason, source="canonical_eslint")
    raw = workspace.root / "scanner-raw" / "eslint.json"
    command = (binary, *source_targets, "--ext", ".js,.jsx,.mjs,.cjs,.ts,.tsx", "--format", "json", "--config", str(config), "--no-config-lookup", "--no-error-on-unmatched-pattern")
    env = _node_env(workspace, web_dir)
    env["NODE_OPTIONS"] = os.getenv("NICO_NODE_OPTIONS", "--max-old-space-size=2048")
    result = _run(runner, command, cwd=web_dir, limits=WorkerLimits(spec.timeout_seconds, max(spec.max_output_chars, 16_000_000)), stdout_path=raw, extra_env=env)
    payload, reason = _read_json(raw)
    findings: list[Any] = []
    if isinstance(payload, list):
        for file_result in payload:
            if not isinstance(file_result, dict):
                continue
            for message in file_result.get("messages") or []:
                if isinstance(message, dict):
                    item = dict(message)
                    item.setdefault("filePath", file_result.get("filePath"))
                    findings.append(item)
    capture_complete = isinstance(payload, list)
    blob = _raw_blob(spec.name, raw, "json")
    return _tool_payload(spec, result, findings=findings, capture_complete=capture_complete, reason=reason, raw_blob=blob, execution_source="nico_standard_eslint_profile", workspace=workspace, valid_returncodes={0, 1}, extra={"project_preparation": {"status": preparation.status, "node_modules_ready": preparation.node_modules_ready} if preparation else {}, "generated_config_sha256": _sha256(config.read_bytes())})


def _typescript_diagnostics(text: str) -> tuple[list[dict[str, Any]], bool]:
    import re

    located = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),(?P<column>\d+)\):\s+error\s+(?P<code>TS\d+):\s+(?P<message>.+)$")
    project = re.compile(r"^error\s+(?P<code>TS\d+):\s+(?P<message>.+)$")
    findings: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    complete = True
    for line in text.splitlines():
        if not line.strip():
            continue
        match = located.match(line.strip())
        if match:
            current = {"file_path": match.group("file"), "line": int(match.group("line")), "column": int(match.group("column")), "code": match.group("code"), "message": match.group("message"), "severity": "high"}
        else:
            match = project.match(line.strip())
            if match:
                # Native project/configuration errors need not have a location.
                current = {"code": match.group("code"), "message": match.group("message"), "severity": "high", "diagnostic_scope": "project"}
            elif current is not None and line[:1].isspace() and not re.search(r"(?:^|:\s*)error\s+TS", line.strip()):
                # tsc emits indented explanations directly after a diagnostic.
                # Oversized or unknown text remains retained but unverified.
                if len(current["message"]) + len(line) + 1 <= 65_536:
                    current["message"] += "\n" + line.rstrip()
                else:
                    current = None
                    complete = False
                continue
            else:
                current = None
                complete = False
                continue
        if len(current["message"]) > 65_536:
            current = None
            complete = False
            continue
        findings.append(current)
    return findings, complete


def _typescript_findings(text: str) -> list[dict[str, Any]]:
    return _typescript_diagnostics(text)[0]


def _owned_typescript_payload(
    spec: ScannerToolSpec, workspace: WorkerWorkspace, observed: dict[str, Any],
    *, target_commit: str, target_tree: str,
) -> dict[str, Any]:
    from nico.scanner_execution_receipt_v1 import invocation_receipt

    source = "owned_confined_native_typescript"
    if observed.get("outcome") != "compiler_observed":
        return _unavailable(spec, str(observed.get("reason") or "owned_compiler_unverified"), source=source)
    raw_bytes, argv = observed.get("_native_stdout"), observed.get("_native_argv")
    native = observed.get("native")
    binding = getattr(workspace, "requester_assessment", None)
    if (not isinstance(raw_bytes, bytes) or not raw_bytes or len(raw_bytes) > 4 * 1024 * 1024
            or _sha256(raw_bytes) != observed.get("native_sha256") or not isinstance(argv, tuple)
            or not argv or not isinstance(native, dict) or not isinstance(native.get("diagnostics"), list)
            or (binding is None and (native["diagnostics"] or "requester_typescript_observation" in observed))
            or native.get("compiler_version") != "6.0.3"
            or not isinstance(native.get("roots"), list) or not native["roots"]
            or not isinstance(native.get("program_inputs"), list) or not native["program_inputs"]
            or not isinstance(native.get("read_inputs"), dict) or not native["read_inputs"]
            or any(not isinstance(observed.get(key), str) or re.fullmatch(r"[a-f0-9]{40}", observed[key]) is None
                   for key in ("producer_commit", "target_commit", "target_tree"))):
        return _unavailable(spec, "owned_compiler_capture_unverified", source=source)
    try:
        document = json.loads(raw_bytes)
        if (document.get("result") != native or document.get("repository") != "BoneManTGRM/NICO"
                or document.get("commit") != target_commit or observed["target_commit"] != target_commit
                or document.get("tree") != target_tree or observed["target_tree"] != target_tree):
            return _unavailable(spec, "owned_compiler_receipt_identity_unverified", source=source)
        if binding is not None:
            from nico.nico_current_typescript_v1 import verify_requester_typescript_observation
            if verify_requester_typescript_observation(observed.get("requester_typescript_observation"), raw_bytes, binding) is not True:
                return _unavailable(spec, "requester_typescript_binding_unverified", source=source)
        raw_path = workspace.root / "scanner-raw" / "typescript-owned-native.json"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(raw_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw_bytes)
        blob = _raw_blob(spec.name, raw_path, "json")
        if "requester_typescript_observation" in observed and (blob["capture_truncated"]
                or blob["sha256"] != observed["native_sha256"]):
            return _unavailable(spec, "requester_compiler_private_retention_unverified", source=source)
    except (AttributeError, ValueError, OSError):
        return _unavailable(spec, "owned_compiler_capture_unverified", source=source)
    result = WorkerCommandResult(
        args=argv, returncode=0, stdout="", stderr="", stdout_bytes=len(raw_bytes),
        scanner_execution_receipt=invocation_receipt(
            argv, cwd=Path("/"), before=[], after=[], returncode=0, timed_out=False
        ),
    )
    return _tool_payload(
        spec, result, findings=[{**row, "code": f"TS{row['code']}",
                                 "file_path": row.get("file"), "severity": "high" if row["category"] == "Error" else "low"}
                                for row in native["diagnostics"]],
        capture_complete=bool(blob["present"]) and not blob["capture_truncated"],
        reason="", raw_blob=blob, execution_source=source, workspace=workspace, valid_returncodes={0},
        extra={
            "scanner_tool_version": "TypeScript " + native["compiler_version"],
            **({"requester_typescript_observation": observed["requester_typescript_observation"]}
               if "requester_typescript_observation" in observed else {}),
            "native_typecheck_input_trace_verified": True,
            "native_typecheck_producer_commit": observed["producer_commit"],
            "native_typecheck_target_commit": observed["target_commit"],
            "native_typecheck_target_tree": observed["target_tree"],
            "native_typecheck_root_count": len(native["roots"]),
            "native_typecheck_program_file_count": len(native["program_inputs"]),
            "native_typecheck_read_file_count": len(native["read_inputs"]),
        },
    )


def _run_typescript(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult], preparation: ProjectCommandPreparation | None) -> dict[str, Any]:
    binding = getattr(workspace, "requester_assessment", None)
    owned = _owned_nico_ci(workspace)
    if binding is not None and not owned:
        return _unavailable(spec, "requester_typescript_target_uncommissioned", source="owned_confined_native_typescript")
    if owned:
        target_commit = _git_text(workspace, "rev-parse", "HEAD").lower()
        target_tree = _git_text(workspace, "rev-parse", "HEAD^{tree}").lower()
        if binding is not None:
            if not isinstance(binding, dict) or (binding.get("commit_sha"), binding.get("tree_sha")) != (target_commit, target_tree):
                return _unavailable(spec, "requester_typescript_checkout_unverified", source="owned_confined_native_typescript")
            from nico.nico_current_typescript_v1 import observe as observe_requester

            return _owned_typescript_payload(spec, workspace, observe_requester(workspace, binding),
                                             target_commit=target_commit, target_tree=target_tree)
        from nico.nico_owned_typescript_install_v1 import observe

        observed = observe(
            workspace.repo_dir, target_repo="BoneManTGRM/NICO",
            target_commit=target_commit, target_tree=target_tree,
        )
        if observed is not None:
            return _owned_typescript_payload(
                spec, workspace, observed, target_commit=target_commit, target_tree=target_tree,
            )
        from nico.nico_ci_typescript_consumer_v1 import run
        return run(spec, workspace)
    if not project_commands_allowed():
        return _unavailable(
            spec,
            f"{spec.name} requires NICO_ALLOW_PROJECT_COMMANDS=true because it may execute project-local commands.",
            source="canonical_typescript",
        )
    web_dir = preparation.web_dir if preparation is not None else workspace.repo_dir
    project_label = web_dir.relative_to(workspace.repo_dir).as_posix() or "."
    tsconfig = web_dir / "tsconfig.json"
    binary = web_dir / "node_modules" / ".bin" / "tsc"
    if preparation is None or not preparation.node_modules_ready:
        return _unavailable(spec, preparation.reason if preparation else "Project dependencies were not prepared.", source="canonical_typescript")
    if not tsconfig.exists() or not binary.exists():
        return _unavailable(spec, f"{project_label}/tsconfig.json or the exact local TypeScript compiler is missing.", source="canonical_typescript")
    raw = workspace.root / "scanner-raw" / "typescript.txt"
    env = _node_env(workspace, web_dir)
    env["NODE_OPTIONS"] = os.getenv("NICO_NODE_OPTIONS", "--max-old-space-size=2048")
    command = (str(binary), "--noEmit", "--pretty", "false", "--incremental", "false", "-p", str(tsconfig))
    result = _run(runner, command, cwd=web_dir, limits=WorkerLimits(spec.timeout_seconds, max(spec.max_output_chars, 8_000_000)), stdout_path=raw, extra_env=env)
    parse_reason = ""
    if not raw.exists():
        text, findings, parsed_complete = "", [], False
        parse_reason = "TypeScript native stdout artifact is missing."
    elif raw.stat().st_size > MAX_PARSE_BYTES:
        text, findings, parsed_complete = "", [], False
        parse_reason = f"TypeScript output exceeded the bounded parse limit of {MAX_PARSE_BYTES} bytes."
    else:
        try:
            text = _read_text(raw, errors="strict")
        except (OSError, UnicodeError, ValueError):
            text, findings, parsed_complete = "", [], False
            parse_reason = "TypeScript native stdout artifact could not be decoded completely as UTF-8."
        else:
            findings, parsed_complete = _typescript_diagnostics(text)
            if not parsed_complete:
                parse_reason = "TypeScript output contains unrecognized or over-limit diagnostic text; complete evidence is unverified."
    consistent = (result.returncode == 0 and not findings) or (result.returncode in {1, 2} and bool(findings))
    if not consistent and not parse_reason:
        parse_reason = "TypeScript exit code and parsed diagnostics disagree; complete evidence is unverified."
    capture_complete = parsed_complete and consistent and not bool(result.stderr.strip())
    reason = "" if capture_complete else parse_reason or redact_text(result.stderr or text or f"TypeScript returned {result.returncode} without parseable diagnostics")[:4000]
    blob = _raw_blob(spec.name, raw, "txt")
    return _tool_payload(spec, result, findings=findings, capture_complete=capture_complete, reason=reason, raw_blob=blob, execution_source="canonical_typescript_project", workspace=workspace, valid_returncodes={0, 1, 2}, extra={"project_preparation": {"status": preparation.status, "node_modules_ready": preparation.node_modules_ready}})


def _history_metadata(workspace: WorkerWorkspace) -> dict[str, Any]:
    def git(*args: str) -> WorkerCommandResult:
        return run_command(("git", *args), cwd=workspace.repo_dir, limits=WorkerLimits(30, 4_000))

    shallow = git("rev-parse", "--is-shallow-repository")
    head = git("rev-parse", "HEAD")
    count = git("rev-list", "--count", "HEAD")
    text = (shallow.stdout or shallow.stderr or "").strip().lower()
    return {
        "full_history_verified": shallow.ok and text == "false",
        "history_depth": "full" if shallow.ok and text == "false" else "shallow_or_unverified",
        "head_sha": (head.stdout or "").strip() if head.ok else "",
        "commit_count": int((count.stdout or "0").strip()) if count.ok and (count.stdout or "").strip().isdigit() else None,
    }


def _run_gitleaks(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    binary = shutil.which("gitleaks")
    if binary is None:
        return _unavailable(spec, "gitleaks is not installed in the worker image.", source="canonical_gitleaks")
    history = _history_metadata(workspace)
    raw = workspace.root / "scanner-raw" / "gitleaks.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    log = workspace.root / "scanner-output" / "gitleaks.log"
    command = (binary, "detect", "--source", ".", "--report-format", "json", "--report-path", str(raw), "--no-banner", "--redact")
    result = _run(runner, command, cwd=workspace.repo_dir, limits=WorkerLimits(spec.timeout_seconds, max(spec.max_output_chars, 4_000_000), native_report_flag="--report-path"), stdout_path=log)
    empty_report_normalized = (
        result.returncode == 0 and result.execution_observed and not result.timed_out
        and not result.output_limit_exceeded and not raw.exists()
    )
    if empty_report_normalized:
        # Preserve legacy absent-report normalization only for observed success.
        # An existing empty capture is not a valid JSON report.
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_text("[]\n", encoding="utf-8")
    payload, reason = _read_json(raw)
    findings = payload if isinstance(payload, list) else []
    blob = _raw_blob(spec.name, raw if raw.exists() else log, "json")
    return _tool_payload(spec, result, findings=findings, capture_complete=isinstance(payload, list), reason=reason, raw_blob=blob, execution_source="canonical_gitleaks_full_history", workspace=workspace, valid_returncodes={0, 1}, full_history_verified=bool(history["full_history_verified"]), extra={**history, "empty_report_normalized": empty_report_normalized})


def _run_trufflehog(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    binary = shutil.which("trufflehog")
    if binary is None:
        return _unavailable(spec, "trufflehog is not installed in the worker image.", source="canonical_trufflehog")
    history = _history_metadata(workspace)
    raw = workspace.root / "scanner-raw" / "trufflehog.jsonl"
    command = (binary, "git", f"file://{workspace.repo_dir}", "--json", "--no-update", "--no-verification")
    result = _run(runner, command, cwd=workspace.repo_dir, limits=WorkerLimits(spec.timeout_seconds, max(spec.max_output_chars, 8_000_000)), stdout_path=raw)
    findings: list[Any] = []
    invalid = 0
    raw_prefix, read_limited = _read_report_bytes(raw) if raw.exists() else (b'', False)
    for line in raw_prefix.decode('utf-8', errors='replace').splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            invalid += 1
            continue
        if isinstance(item, dict):
            findings.append(item)
        else:
            invalid += 1
    blob = _raw_blob(spec.name, raw, "jsonl")
    return _tool_payload(spec, result, findings=findings, capture_complete=invalid == 0 and not read_limited, reason="" if invalid == 0 else f"{invalid} TruffleHog output line(s) were not valid JSON", raw_blob=blob, execution_source="canonical_trufflehog_full_history", workspace=workspace, valid_returncodes={0, 183}, full_history_verified=bool(history["full_history_verified"]), extra={**history, "invalid_json_lines": invalid})


def _run_cppcheck(spec: ScannerToolSpec, workspace: WorkerWorkspace,
                  runner: Callable[..., WorkerCommandResult]) -> dict[str, Any]:
    """Prepared evidence handler; deliberately absent from production dispatch.

    Activation requires the separately qualified isolated worker. No build,
    repository configuration, addon or inline suppression is requested here.
    """
    import xml.etree.ElementTree as ET
    from nico.cppcheck_native_output import NativeOutputRedactionRequired, parse_native
    from nico.node_scanner_applicability_v1 import valid_input_inventory
    from nico.scanner_execution_receipt_v1 import write_generated_config

    inventory = workspace.node_input_inventory or {}
    targets = inventory.get('cpp_input_paths') or []
    if not valid_input_inventory(inventory, str(inventory.get('commit_sha') or '')) or not isinstance(targets, list) or not targets or len(targets) > 20_000:
        return _unavailable(spec, 'Complete source-bound C/C++ input inventory is unavailable.', source='cppcheck_source_inventory')
    root = workspace.repo_dir.resolve()
    if any(not isinstance(path, str) or '\n' in path or '\r' in path or
           (root / path).is_symlink() or not (root / path).resolve().is_relative_to(root) for path in targets):
        return _unavailable(spec, 'C/C++ target boundary is unverified.', source='cppcheck_source_inventory')
    executable = shutil.which('cppcheck')
    if not executable:
        payload = _unavailable(spec, 'Cppcheck is not installed.', source='cppcheck_standalone')
        payload['applicability_evidence'] = inventory
        return payload
    raw_dir = workspace.root / 'scanner-raw'
    raw_dir.mkdir(parents=True, exist_ok=True)
    file_list, xml_file, progress = (raw_dir / name for name in ('cppcheck-inputs.txt', 'cppcheck.xml', 'cppcheck-progress.txt'))
    xml_file.unlink(missing_ok=True)
    progress.unlink(missing_ok=True)
    write_generated_config(file_list, ''.join('./' + path + '\n' for path in targets))
    command = (executable, '--xml', '--enable=warning,style,performance,portability,information',
               '--check-level=normal', '--max-configs=12', '--std=c++20', '--std=c11',
               '--platform=unix64', '-j2', '--file-list=' + str(file_list), '--output-file=' + str(xml_file))
    result = _run(runner, command, cwd=workspace.repo_dir,
        limits=WorkerLimits(spec.timeout_seconds, spec.max_output_chars), stdout_path=progress)
    native_xml = progress_text = ''
    parse_complete = False
    findings: list[dict[str, Any]] = []
    limitations: list[dict[str, Any]] = []
    try:
        if xml_file.stat().st_size > MAX_PARSE_BYTES or progress.stat().st_size > MAX_PARSE_BYTES:
            raise ValueError('cppcheck_output_limit_exceeded')
        native_xml = xml_file.read_text(encoding='utf-8')
        progress_text = progress.read_text(encoding='utf-8')
        findings, limitations, _ = parse_native(native_xml, progress_text, targets)
        for finding in findings:
            finding['commit_sha'] = inventory['commit_sha']
        parse_complete = True
    except NativeOutputRedactionRequired:
        from dataclasses import replace
        return _tool_payload(spec, replace(result, stdout='', stderr=''), findings=[], capture_complete=False,
            reason='Cppcheck native output requires redaction before retention.', raw_blob={},
            execution_source='cppcheck_standalone', workspace=workspace, valid_returncodes={0})
    except (OSError, UnicodeError, ValueError, ET.ParseError):
        pass
    observed = sorted({match.group(1).removeprefix('./') for match in re.finditer(r'^Checking (.+?) \.\.\.$', progress_text, re.M)} & set(targets))
    coverage = {'requested_targets': targets, 'requested_target_count': len(targets),
        'observed_targets': observed, 'observed_target_count': len(observed),
        'unobserved_targets': sorted(set(targets) - set(observed)),
        'observation_scope': 'native_checking_messages; process and diagnostics retained separately',
        'all_repository_configurations_analyzed': False, 'repository_build_executed': False,
        'profile': 'standalone C11/C++20 unix64, at most 12 preprocessing configurations per file',
        'limitations': limitations, 'input_inventory_sha256': inventory['inventory_sha256']}
    envelope = raw_dir / 'cppcheck-native.json'
    envelope.write_text(json.dumps({'native_xml': native_xml, 'progress_log': progress_text,
        'coverage': coverage}, sort_keys=True), encoding='utf-8')
    extra = {'cppcheck_source_coverage': coverage, 'applicability_evidence': inventory}
    if parse_complete and not result.timed_out and result.returncode == 0 and (
        len(observed) != len(targets) or any(item['rule_id'] != 'checkersReport' for item in limitations)
    ):
        partial_reason = 'Native C/C++ target or preprocessing limitations remain; retained findings require review.'
        extra.update(status='partial', verified_for_this_report=False,
            reason=partial_reason, failure_or_unavailable_reason=partial_reason)
    return _tool_payload(spec, result, findings=findings, capture_complete=parse_complete,
        reason='' if parse_complete else 'Cppcheck XML output could not be captured and parsed completely.',
        raw_blob=_raw_blob(spec.name, envelope, 'json'), execution_source='cppcheck_standalone', workspace=workspace,
        valid_returncodes={0},
        extra=extra)


def _run_problem_tool(spec: ScannerToolSpec, workspace: WorkerWorkspace, runner: Callable[..., WorkerCommandResult], preparation: ProjectCommandPreparation | None) -> dict[str, Any]:
    handlers = {
        "pip-audit": lambda: _run_pip_audit(spec, workspace, runner),
        "npm-audit": lambda: _run_npm_audit(spec, workspace, runner),
        "osv-scanner": lambda: _run_osv(spec, workspace, runner),
        "bandit": lambda: _run_bandit(spec, workspace, runner),
        "semgrep": lambda: _run_semgrep(spec, workspace, runner),
        "eslint": lambda: _run_eslint(spec, workspace, runner, preparation),
        "typescript": lambda: _run_typescript(spec, workspace, runner, preparation),
        "gitleaks": lambda: _run_gitleaks(spec, workspace, runner),
        "trufflehog": lambda: _run_trufflehog(spec, workspace, runner),
    }
    return handlers[spec.name]()


def _git_text(workspace: WorkerWorkspace, *args: str) -> str:
    try:
        result = run_command(("git", *args), cwd=workspace.repo_dir, limits=WorkerLimits(30, 4_000))
    except Exception:
        return ""
    return (result.stdout or "").strip() if result.ok else ""


def verify_source_checkout(payload: dict[str, Any], workspace: WorkerWorkspace, commit_sha: str) -> dict[str, Any]:
    """Fail closed when preparation or execution changes the assessed source.

    Installed untracked dependencies may be added. Changes to committed inputs
    cannot acquire exact-source credit simply because the HEAD label is intact.
    """
    if len(commit_sha) != 40 or any(character not in '0123456789abcdef' for character in commit_sha):
        # Low-level unbound tool results remain unbound; the complete gate already
        # rejects them. Production workers supply an exact snapshot commit.
        return payload
    try:
        result = run_command(
            ('git', '-c', 'core.fsmonitor=false', 'diff', '--quiet', '--no-ext-diff', '--no-textconv', commit_sha, '--'),
            cwd=workspace.repo_dir, limits=WorkerLimits(30, 4000),
        )
        unchanged = result.ok and _git_text(workspace, 'rev-parse', 'HEAD').lower() == commit_sha
    except Exception:
        unchanged = False
    payload['source_checkout_verified'] = unchanged
    if not unchanged:
        reason = 'Assessed source changed or became unverifiable during dependency preparation or scanner execution; exact-source coverage is unverified.'
        payload.update(status='failed', completed=False, verified=False, verified_complete=False,
                       verified_for_this_report=False, applicable=True, evidence_required=True,
                       reason=reason, failure_reason=reason, failure_or_unavailable_reason=reason)
    return payload


def _owned_nico_ci(workspace: WorkerWorkspace) -> bool:
    return _target_repository(workspace) == "BoneManTGRM/NICO"


def _target_repository(workspace: WorkerWorkspace) -> str:
    remote = _git_text(workspace, "config", "--get", "remote.origin.url")
    value = remote.replace("https://github.com/", "").replace("git@github.com:", "").removesuffix(".git").strip("/")
    return value or "unavailable"


def _application_commit_sha() -> str:
    for name in ("NICO_RELEASE_SHA", "RAILWAY_GIT_COMMIT_SHA", "RENDER_GIT_COMMIT", "GITHUB_SHA", "COMMIT_SHA", "SOURCE_VERSION"):
        value = str(os.getenv(name) or "").strip().lower()
        if len(value) == 40 and all(character in "0123456789abcdef" for character in value):
            return value
    return "unavailable"


def _scanner_provenance(workspace: WorkerWorkspace) -> dict[str, Any]:
    target_commit = _git_text(workspace, "rev-parse", "HEAD").lower() or "unavailable"
    application_commit = _application_commit_sha()
    return {
        "target_repository": _target_repository(workspace),
        "target_commit_sha": target_commit,
        "application_commit_sha": application_commit,
        "target_exact_commit_verified": len(target_commit) == 40,
        "application_and_target_commit_equal": (
            application_commit == target_commit
            if application_commit != "unavailable" and target_commit != "unavailable"
            else None
        ),
        "scanner_pipeline_version": VERSION,
        "worker_image_digest": str(os.getenv("NICO_WORKER_IMAGE_DIGEST") or os.getenv("RAILWAY_IMAGE_DIGEST") or "unavailable"),
        "intentional_frozen_sha_scan_supported": True,
    }


def node_inapplicability_result(
    spec: ScannerToolSpec,
    workspace: WorkerWorkspace,
    inventory: dict[str, Any],
    target_commit: str,
) -> dict[str, Any] | None:
    """Shared hosted/snapshot decision, with retained observation bytes, not a scan."""
    from nico.node_scanner_applicability_v1 import SOURCE_REASONS, justified_inapplicability, observation_bytes

    if not justified_inapplicability(inventory, spec.name, target_commit):
        return None
    raw = workspace.root / "scanner-raw" / f"{spec.name}-applicability.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(observation_bytes(inventory, spec.name))
    blob = _raw_blob(spec.name, raw, "json")
    payload = _unavailable(spec, SOURCE_REASONS[spec.name], source="complete_source_input_inventory")
    payload.update({
        "status": "not_applicable", "applicable": False, "evidence_required": False,
        "completed": False, "verified": False, "verified_for_this_report": False,
        "execution_observed_for_this_report": False,
        "applicability_reason": SOURCE_REASONS[spec.name], "applicability_evidence": inventory,
        "failure_or_unavailable_reason": "", "no_vulnerabilities_claimed": False,
        "raw_artifact_capture_complete": True, "raw_artifact_sha256": blob["sha256"],
        "raw_artifact_format": "json", "raw_artifact_bytes": blob["retained_bytes"],
        "_raw_artifact_blob": blob,
    })
    return payload


def run_canonical_scanner_tools(
    workspace: WorkerWorkspace,
    specs: tuple[ScannerToolSpec, ...] = TOOL_SPECS,
    *,
    runner: Callable[..., WorkerCommandResult] = run_command,
    fallback_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not workspace.repo_dir.is_dir():
        raise ValueError("workspace repo directory must exist before scanner tools run")
    selected = tuple(specs)
    from nico.node_scanner_applicability_v1 import (
        SOURCE_REASONS, inspect_node_inputs,
    )
    # Observe source before npm preparation can introduce dependency inputs.
    target_commit = _git_text(workspace, "rev-parse", "HEAD").lower()
    from nico.scanner_package_inventory_v1 import inspect_package_sources
    workspace = replace(workspace, package_input_inventory=inspect_package_sources(workspace.repo_dir, target_commit))
    node_inventory = inspect_node_inputs(
        workspace.repo_dir, target_commit, requester_scope=workspace.requester_assessment is not None,
    ) if any(
        spec.name in SOURCE_REASONS for spec in selected
    ) else {}
    needs_node = any(spec.name == "eslint" or (spec.name == "typescript" and not _owned_nico_ci(workspace)) for spec in selected)
    preparation = None
    if needs_node and workspace.requester_assessment is None:
        if project_commands_allowed():
            preparation = prepare_project_commands(workspace, runner=runner)
        else:
            preparation = ProjectCommandPreparation(
                "unavailable", resolve_node_project_dir(workspace.repo_dir), False,
                "Project-tool preparation requires NICO_ALLOW_PROJECT_COMMANDS=true.",
            )
    tool_results: list[dict[str, Any]] = []
    raw_blobs: dict[str, Any] = {}
    for spec in selected:
        payload = node_inapplicability_result(spec, workspace, node_inventory, target_commit)
        if payload is None:
            if spec.name in REQUIRED_EVIDENCE_TOOLS:
                payload = _run_problem_tool(spec, workspace, runner, preparation)
            elif fallback_runner is not None:
                payload = fallback_runner(spec, workspace, runner=runner)
            else:
                continue
        payload = verify_source_checkout(payload, workspace, target_commit)
        blob = payload.pop("_raw_artifact_blob", None) if isinstance(payload, dict) else None
        if isinstance(blob, dict):
            raw_blobs[spec.name] = blob
        tool_results.append(payload)
    tools = {item["tool"]: item for item in tool_results if isinstance(item, dict) and item.get("tool")}
    normalized = normalize_scanner_worker_artifact({"tools": tools})
    required_statuses = {name: str(tools.get(name, {}).get("status") or "missing") for name in REQUIRED_EVIDENCE_TOOLS}
    evidence_complete = all(status == "completed" for status in required_statuses.values())
    provenance = _scanner_provenance(workspace)
    artifact = {
        "artifact_schema": "nico.scanner_worker.v3",
        "scanner_contract_version": "nico.scanner_worker.v3",
        "scanner_pipeline_version": VERSION,
        "tools": tools,
        "normalized": normalized,
        "project_preparation": {
            "status": preparation.status,
            "node_modules_ready": preparation.node_modules_ready,
            "reason": preparation.reason,
            "returncode": preparation.returncode,
            "timed_out": preparation.timed_out,
            "output_truncated": preparation.output_truncated,
        } if preparation else {"status": "not_required", "node_modules_ready": False},
        "required_scanner_statuses": required_statuses,
        "required_scanner_completion": evidence_complete,
        "raw_artifact_capture_complete": all(
            name in raw_blobs
            and raw_blobs[name].get("present") is True
            and bool(raw_blobs[name].get("sha256"))
            for name in REQUIRED_EVIDENCE_TOOLS
        ),
        "raw_artifact_blobs": raw_blobs,
        "deterministic_fingerprints": {name: tools.get(name, {}).get("deterministic_fingerprint") for name in REQUIRED_EVIDENCE_TOOLS},
        "observed_failure_is_not_verified_evidence": True,
        "missing_evidence_is_not_clean": True,
        "scanner_provenance": provenance,
        "target_commit_sha": provenance["target_commit_sha"],
        "target_repository": provenance["target_repository"],
        "application_commit_sha": provenance["application_commit_sha"],
        "provenance_verified": provenance["target_exact_commit_verified"],
    }
    artifact["artifact_hash"] = _sha256(
        json.dumps(
            {key: value for key, value in artifact.items() if key != "raw_artifact_blobs"},
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    return artifact


def materialize_raw_artifacts(
    artifact: dict[str, Any],
    destination_root: Path,
    *,
    repository: str,
    commit_sha: str,
    run_id: str,
) -> dict[str, Any]:
    blobs = artifact.pop("raw_artifact_blobs", {})
    destination = destination_root / hashlib.sha256(repository.encode("utf-8")).hexdigest()[:16] / commit_sha / run_id
    destination.mkdir(parents=True, exist_ok=True)
    retained: dict[str, Any] = {}
    errors: list[str] = []
    for tool, blob in sorted(blobs.items() if isinstance(blobs, dict) else []):
        try:
            compressed = bytes.fromhex(str(blob.get("gzip_hex") or ""))
            if _sha256(compressed) != blob.get("gzip_sha256"):
                raise ValueError("compressed artifact checksum mismatch")
            raw = gzip.decompress(compressed)
            if _sha256(raw) != blob.get("sha256"):
                raise ValueError("raw artifact checksum mismatch")
            filename = str(blob.get("filename") or f"{tool}.raw.gz").replace("/", "_")
            path = destination / filename
            path.write_bytes(compressed)
            path.chmod(0o600)
            retained[tool] = {
                "storage_key": str(path.relative_to(destination_root)),
                "filename": filename,
                "sha256": blob.get("sha256"),
                "gzip_sha256": blob.get("gzip_sha256"),
                "raw_format": blob.get("raw_format"),
                "retained_bytes": blob.get("retained_bytes"),
                "gzip_bytes": blob.get("gzip_bytes"),
                "redacted": True,
            }
        except Exception as exc:
            errors.append(f"{tool}: {type(exc).__name__}: {exc}")
    manifest = {
        "schema": "nico.scanner_raw_artifacts.v1",
        "repository": repository,
        "commit_sha": commit_sha,
        "run_id": run_id,
        "pipeline_version": VERSION,
        "artifacts": retained,
        "errors": errors,
    }
    manifest_path = destination / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    manifest_path.chmod(0o600)
    complete = not errors and all(name in retained for name in REQUIRED_EVIDENCE_TOOLS)
    tools = artifact.get("tools") if isinstance(artifact.get("tools"), dict) else {}
    for tool in REQUIRED_EVIDENCE_TOOLS:
        payload = tools.get(tool) if isinstance(tools.get(tool), dict) else None
        if payload is None:
            continue
        payload["raw_artifact_retention_complete"] = tool in retained
        if tool in retained:
            payload["raw_artifact"] = retained[tool]
        else:
            payload["verified_for_this_report"] = False
            if payload.get("status") == "completed":
                payload["status"] = "failed"
            reason = "The complete redacted raw scanner artifact was not retained."
            payload["reason"] = reason
            payload["failure_or_unavailable_reason"] = reason
    artifact["raw_artifacts"] = retained
    artifact["raw_artifact_manifest_storage_key"] = str(manifest_path.relative_to(destination_root))
    artifact["raw_artifact_retention_complete"] = complete
    artifact["raw_artifact_retention_errors"] = errors
    artifact["normalized"] = normalize_scanner_worker_artifact({"tools": tools})
    artifact["required_scanner_statuses"] = {
        name: str((tools.get(name) or {}).get("status") or "missing")
        for name in REQUIRED_EVIDENCE_TOOLS
    }
    artifact["required_scanner_completion"] = all(
        status == "completed" for status in artifact["required_scanner_statuses"].values()
    )
    artifact["scanner_evidence_ready"] = bool(artifact.get("required_scanner_completion")) and complete
    return artifact


def install_scanner_evidence_pipeline_v1() -> dict[str, Any]:
    from nico import hosted_scanner_worker
    from nico import scanner_tool_runners

    if getattr(hosted_scanner_worker, _PATCH_MARKER, False):
        return {"status": "already_installed", "version": VERSION}
    original_tool = scanner_tool_runners.run_scanner_tool

    def final_run_scanner_tools(
        workspace: WorkerWorkspace,
        specs: tuple[ScannerToolSpec, ...] = TOOL_SPECS,
        *,
        runner: Callable[..., WorkerCommandResult] = run_command,
    ) -> dict[str, Any]:
        return run_canonical_scanner_tools(
            workspace,
            specs,
            runner=runner,
            fallback_runner=original_tool,
        )

    hosted_scanner_worker.run_scanner_tools = final_run_scanner_tools
    original_worker = hosted_scanner_worker.run_hosted_scanner_worker

    def hosted_worker_with_retained_raw_artifacts(payload: dict[str, Any]) -> dict[str, Any]:
        artifact = original_worker(payload)
        if not isinstance(artifact, dict) or not isinstance(artifact.get("raw_artifact_blobs"), dict):
            return artifact
        checkout = artifact.get("checkout") if isinstance(artifact.get("checkout"), dict) else {}
        commit_sha = str(checkout.get("commit_sha") or artifact.get("target_commit_sha") or "unknown")
        repository = str(artifact.get("repository") or payload.get("repository") or "unknown/unknown")
        run_id = str(artifact.get("run_id") or "unknown")
        materialize_raw_artifacts(
            artifact,
            Path(DEFAULT_RAW_ROOT),
            repository=repository,
            commit_sha=commit_sha,
            run_id=run_id,
        )
        previous_state = str(artifact.get("worker_execution_state") or "completed")
        artifact["scanner_evidence_gate"] = {
            "status": "passed" if artifact.get("scanner_evidence_ready") else "blocked",
            "required_tools": list(REQUIRED_EVIDENCE_TOOLS),
            "tool_statuses": artifact.get("required_scanner_statuses") or {},
            "raw_artifact_retention_complete": artifact.get("raw_artifact_retention_complete") is True,
            "target_commit_sha": commit_sha,
            "missing_evidence_is_not_clean": True,
        }
        artifact["worker_execution_state_before_evidence_gate"] = previous_state
        artifact["worker_execution_state"] = "completed" if artifact.get("scanner_evidence_ready") else "partial"
        if not artifact.get("scanner_evidence_ready"):
            artifact["human_review_required"] = True
            notes = artifact.setdefault("unavailable_data_notes", [])
            if isinstance(notes, list):
                note = "Scanner evidence is not client-ready until every required scanner completes and every redacted raw artifact is retained."
                if note not in notes:
                    notes.append(note)
        artifact["retention_note"] = (
            "Complete redacted scanner outputs were retained outside the temporary checkout; "
            "the checkout was deleted after artifact generation."
        )
        artifact["artifact_hash"] = _sha256(
            json.dumps(
                {key: value for key, value in artifact.items() if key != "artifact_hash"},
                sort_keys=True,
                default=str,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        return artifact

    hosted_scanner_worker.run_hosted_scanner_worker = hosted_worker_with_retained_raw_artifacts
    # Several legacy runtime modules imported the worker by value. Rebind every
    # loaded NICO module to the same final worker so no stale execution path can
    # bypass complete capture or durable raw-artifact retention.
    for module in tuple(sys.modules.values()):
        name = str(getattr(module, "__name__", ""))
        if name.startswith("nico.") and hasattr(module, "run_hosted_scanner_worker"):
            setattr(module, "run_hosted_scanner_worker", hosted_worker_with_retained_raw_artifacts)

    setattr(hosted_scanner_worker, _PATCH_MARKER, True)
    return {
        "status": "installed",
        "version": VERSION,
        "required_tools": list(REQUIRED_EVIDENCE_TOOLS),
        "full_output_capture": True,
        "durable_redacted_raw_artifacts": True,
        "frozen_sha_determinism_supported": True,
        "public_scanner_tool_api_unchanged": True,
    }


__all__ = [
    "VERSION",
    "REQUIRED_EVIDENCE_TOOLS",
    "install_scanner_evidence_pipeline_v1",
    "materialize_raw_artifacts",
    "run_canonical_scanner_tools",
]
