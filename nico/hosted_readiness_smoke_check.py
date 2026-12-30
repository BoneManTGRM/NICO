from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from nico.hosted_scanner_runtime_diagnostics import REQUIRED_RUNTIME_TOOLS

DEFAULT_ENDPOINTS = (
    "/health",
    "/operations/readiness",
    "/diagnostics/hosted-scanner-runtime",
    "/diagnostics/release-readiness",
)
REQUIRED_PAYLOAD_STATUSES = {
    "/health": {"ok"},
    "/operations/readiness": {"ready"},
    "/diagnostics/hosted-scanner-runtime": {"ok"},
    "/diagnostics/release-readiness": {"ok"},
}


@dataclass(frozen=True)
class EndpointCheck:
    path: str
    ok: bool
    status_code: int | None
    error: str
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "ok": self.ok,
            "status_code": self.status_code,
            "error": self.error,
            "payload": self.payload,
        }


def normalize_base_url(value: str) -> str:
    cleaned = (value or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("Hosted NICO API URL is required.")
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("Hosted NICO API URL must start with http:// or https://.")
    return cleaned


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


def _web_ready(path: str, body: dict[str, Any]) -> bool:
    if path == "/health":
        return True
    if body.get("blockers") != []:
        return False
    if path == "/operations/readiness":
        rows = body.get("checks")
        if not isinstance(rows, list) or not all(
            isinstance(r, dict) and isinstance(r.get("id"), str)
            and r.get("passed") is True and r.get("status") == "passed" for r in rows
        ):
            return False
        checks = {r["id"]: r for r in rows}
        required_ids = {
            "deployment_commit_available", "deployment_matches_expected", "report_truth_guard_active",
            "durable_storage", "storage_schema_verified", "runtime_config_loaded", "required_routes_registered",
            "operator_admin_configured", "scanner_recovery_queue_clear",
            "assessment_recovery_queue_clear", "backup_restore_verified",
        }
        return (
            required_ids <= checks.keys() and body.get("artifact_schema") == "nico.operations_readiness.v1"
            and body.get("backup_restore_evaluation") == "live"
            and body.get("operational_ready") is True and body.get("warnings") == []
            and body.get("missing_routes") == [] and body.get("client_delivery_allowed") is False
            and len(checks) == len(rows)
            and all(checks.get(key, {}).get("required") is True
                    and checks[key].get("observed") is value
                    for key, value in (("project_commands_disabled", False), ("scanner_execution_enabled", True)))
        )
    if path == "/diagnostics/release-readiness":
        chain = body.get("patch_chain")
        return (
            body.get("missing_components") == [] and body.get("client_delivery_allowed_default") is False
            and isinstance(chain, dict) and all(value is True for value in chain.values())
            and {"release_readiness_summary_patch", "final_evidence_score_bridge", "client_final_review_gate",
                 "evidence_artifact_bundle", "report_full_detail_export"} <= chain.keys()
        )
    config, summary, tools = body.get("config"), body.get("summary"), body.get("tools")
    if not isinstance(config, dict) or not isinstance(summary, dict) or not isinstance(tools, list):
        return False
    scanners = [s["tool"] for s in REQUIRED_RUNTIME_TOOLS if s["category"] != "runtime"]
    return (
        path == "/diagnostics/hosted-scanner-runtime" and body.get("scope") == "web"
        and body.get("project_worker_capability") == "unverified"
        and config.get("NICO_ALLOW_PROJECT_COMMANDS") is False
        and config.get("NICO_ENABLE_HOSTED_SCANNER_AUTORUN") is True
        and config.get("NICO_ENABLE_FULL_HISTORY_SECRET_SCAN") is True
        and summary.get("runtime_ready") is True and summary.get("scanner_tools_missing") == []
        and summary.get("scanner_tools_installed") == scanners
        and type(summary.get("missing_count")) is int and summary["missing_count"] == 0
        and summary.get("installed_count") == summary.get("required_scanner_tool_count") == len(scanners)
        and len(tools) == len(REQUIRED_RUNTIME_TOOLS)
        and all(isinstance(row, dict) and all(row.get(k) == v for k, v in spec.items())
                and row.get("installed") is True and row.get("status") == "installed"
                and type(row.get("returncode")) is int and row["returncode"] == 0
                and isinstance(row.get("path"), str) and bool(row["path"].strip())
                for row, spec in zip(tools, REQUIRED_RUNTIME_TOOLS))
    )


def _read_json(url: str, timeout_seconds: int = 15, opener: Callable[..., Any] = urlopen) -> tuple[int | None, dict[str, Any], str]:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "nico-readiness-smoke-check"})
    try:
        with opener(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
            status = getattr(response, "status", None) or getattr(response, "code", None)
            return int(status) if status is not None else None, json.loads(raw or "{}", object_pairs_hook=_unique_fields), ""
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            payload = {"body": body}
        return exc.code, payload, f"HTTP {exc.code}"
    except (URLError, TimeoutError, OSError) as exc:
        return None, {}, str(exc)
    except ValueError:
        return None, {}, "Invalid or ambiguous JSON"


def check_endpoint(base_url: str, path: str, timeout_seconds: int = 15, opener: Callable[..., Any] = urlopen) -> EndpointCheck:
    base = normalize_base_url(base_url)
    normalized_path = "/" + path.lstrip("/")
    status, payload, error = _read_json(f"{base}{normalized_path}", timeout_seconds=timeout_seconds, opener=opener)
    if not isinstance(payload, dict):
        return EndpointCheck(normalized_path, False, status, "Expected JSON object", {})
    ok = bool(status and 200 <= status < 300 and not error)
    required_statuses = REQUIRED_PAYLOAD_STATUSES.get(normalized_path)
    if ok and required_statuses:
        observed_status = str(payload.get("status") or "missing")
        if observed_status not in required_statuses:
            ok = False
            expected = ", ".join(sorted(required_statuses))
            error = f"Semantic status {observed_status}; expected {expected}"
        elif not _web_ready(normalized_path, payload):
            ok = False
            error = "Failed or incomplete web readiness evidence"
    return EndpointCheck(path=normalized_path, ok=ok, status_code=status, error=error, payload=payload)


def run_smoke_check(base_url: str, endpoints: tuple[str, ...] = DEFAULT_ENDPOINTS, timeout_seconds: int = 15, opener: Callable[..., Any] = urlopen) -> dict[str, Any]:
    checks = [check_endpoint(base_url, path, timeout_seconds=timeout_seconds, opener=opener) for path in endpoints]
    failed = [item for item in checks if not item.ok]
    return {
        "status": "passed" if checks and not failed else "failed",
        "scope": "web",
        "project_worker_capability": "unverified",
        "base_url": normalize_base_url(base_url),
        "endpoint_count": len(checks),
        "passed_count": len(checks) - len(failed),
        "failed_count": len(failed),
        "checks": [item.as_dict() for item in checks],
        "guardrail": "Web smoke cannot authorize any project worker. Require independently verified capability for every applicable profile. It does not approve client delivery, lift scores, or replace human review.",
    }


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    base_url = args[0] if args else os.getenv("NICO_API_URL") or os.getenv("NEXT_PUBLIC_NICO_API_URL") or ""
    try:
        result = run_smoke_check(base_url)
    except ValueError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, indent=2, sort_keys=True))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
