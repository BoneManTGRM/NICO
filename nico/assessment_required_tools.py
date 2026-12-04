from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable

import nico.snapshot_assessment_handlers as snapshot_handlers
import nico.snapshot_scanner_worker as snapshot_worker


TOOL_POLICY_VERSION = "nico-required-assessment-tools-v4"
REQUIRED_DEPENDENCY_TOOLS: tuple[str, ...] = ("osv-scanner", "pip-audit", "npm-audit")
REQUIRED_DEPENDENCY_TOOL = "osv-scanner"
REQUIRED_EXACT_SNAPSHOT_TOOLS: tuple[str, ...] = (
    # Collect fast current-tree evidence first so full-history work cannot consume
    # the entire bounded run before dependency and static coverage is attempted.
    "nico-secrets",
    "nico-static",
    "bandit",
    "semgrep",
    *REQUIRED_DEPENDENCY_TOOLS,
    # Full-history scanners are intentionally last and independently disclose
    # timeout, shallow history, CLI failure, and findings.
    "gitleaks",
    "trufflehog",
)

_ORIGINAL_START_SNAPSHOT_SCAN: Callable[[dict[str, Any]], dict[str, Any]] = snapshot_worker.start_snapshot_scan


def complete_assessment_tools(requested: Any) -> list[str]:
    """Return a stable, de-duplicated tool request with mandatory evidence tools.

    Browser clients may carry an older explicit tool list. An explicit list previously
    caused ``scanner_worker.selected_tools`` to omit every newly added scanner. This
    function keeps caller-selected optional tools while ensuring the exact-snapshot
    evidence needed by current scoring is requested on every authorized assessment.

    OSV source resolution is intentionally corroborated by pip-audit and npm audit.
    Current-tree and dependency analyzers are ordered before full-history scanners.
    That ordering does not weaken history requirements; it prevents a long history
    fetch or scan from starving every later evidence category under the total timeout.
    """

    values = requested if isinstance(requested, list) else []
    normalized = [str(item).strip() for item in values if str(item).strip()]
    return list(dict.fromkeys([*REQUIRED_EXACT_SNAPSHOT_TOOLS, *normalized]))


def start_snapshot_scan_with_required_tools(payload: dict[str, Any], *, worker_contract: dict | None = None,
                                            cpp_contract: dict | None = None, requester_reservation: str | None = None,
                                            expected_parent_scan_id: str | None = None, owned_proof_compiler=None) -> dict[str, Any]:
    if expected_parent_scan_id is not None and cpp_contract is None:
        raise ValueError("requester_native_parent_requires_contract")
    if owned_proof_compiler is not None and requester_reservation is None:
        raise ValueError("owned_proof_reservation_required")
    if requester_reservation is not None and (worker_contract is not None or cpp_contract is not None):
        raise ValueError("requester_ordinary_scan_profile_mismatch")
    if worker_contract is not None and cpp_contract is not None:
        raise ValueError('worker_profiles_are_mutually_exclusive')
    request = deepcopy(payload)
    original = request.get("tools") if isinstance(request.get("tools"), list) else []
    required = REQUIRED_EXACT_SNAPSHOT_TOOLS
    from nico.assessment_cpp_production_selection import requester_native_context

    if requester_reservation is not None or (cpp_contract is not None and requester_native_context(request)):
        required = snapshot_worker.REQUESTER_PARENT_ANALYZERS
        request["tools"] = list(required)
    else:
        # Preserve an already-complete legacy client request, including its order.
        missing = [tool for tool in required if tool not in original]
        request["tools"] = list(original) if not missing else complete_assessment_tools(original)
    if worker_contract is not None:
        # An explicit internal dispatch profile is not a replacement for this
        # assessment's required scanner set. Missing tools must remain visible.
        result = _ORIGINAL_START_SNAPSHOT_SCAN(request, worker_contract=worker_contract)
    elif cpp_contract is not None:
        parent = {"expected_parent_scan_id": expected_parent_scan_id} if expected_parent_scan_id is not None else {}
        result = _ORIGINAL_START_SNAPSHOT_SCAN(request, cpp_contract=cpp_contract, **parent)
    elif requester_reservation is not None:
        options = {} if owned_proof_compiler is None else {"owned_proof_compiler": owned_proof_compiler}
        result = _ORIGINAL_START_SNAPSHOT_SCAN(request, requester_reservation=requester_reservation, **options)
    else:
        result = _ORIGINAL_START_SNAPSHOT_SCAN(request)
    if isinstance(result, dict):
        result = deepcopy(result)
        result["tool_policy"] = {
            "version": TOOL_POLICY_VERSION,
            "required_tools": list(required),
            "required_dependency_tools": list(REQUIRED_DEPENDENCY_TOOLS),
            "required_dependency_tool": REQUIRED_DEPENDENCY_TOOL,
            "requested_tools": list(request["tools"]),
            "stale_client_tools_repaired": request["tools"] != original,
            "dependency_corroboration_rule": "OSV source-resolution records are compared with pip-audit and npm audit resolved dependency evidence before being treated as confirmed installed vulnerabilities.",
            "execution_order_rule": "Current-tree and dependency evidence runs before full-history secret scanning so one expensive history operation cannot starve all later evidence categories.",
            "rule": "Exact-snapshot assessment scoring must request its current-tree, semantic-static, git-history, and corroborating dependency evidence tools even when a stale client sends an older explicit list.",
        }
    return result


def install_required_assessment_tools() -> dict[str, Any]:
    installed = bool(getattr(snapshot_worker, "_nico_required_assessment_tools_installed", False))
    snapshot_worker.start_snapshot_scan = start_snapshot_scan_with_required_tools
    snapshot_handlers.start_snapshot_scan = start_snapshot_scan_with_required_tools
    snapshot_worker._nico_required_assessment_tools_installed = True
    return {
        "status": "already_installed" if installed else "installed",
        "version": TOOL_POLICY_VERSION,
        "required_tools": list(REQUIRED_EXACT_SNAPSHOT_TOOLS),
        "required_dependency_tools": list(REQUIRED_DEPENDENCY_TOOLS),
        "required_dependency_tool": REQUIRED_DEPENDENCY_TOOL,
        "rule": "New Mid and Full exact-snapshot runs always request the evidence tools required by their active scoring model; unavailable execution remains disclosed rather than treated as clean or silently omitted.",
    }


__all__ = [
    "REQUIRED_DEPENDENCY_TOOL",
    "REQUIRED_DEPENDENCY_TOOLS",
    "REQUIRED_EXACT_SNAPSHOT_TOOLS",
    "TOOL_POLICY_VERSION",
    "complete_assessment_tools",
    "install_required_assessment_tools",
    "start_snapshot_scan_with_required_tools",
]
