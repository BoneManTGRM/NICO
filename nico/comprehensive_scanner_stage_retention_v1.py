from __future__ import annotations

from copy import deepcopy
from functools import wraps
from typing import Any, Mapping

from fastapi import FastAPI

from nico.comprehensive_production_capabilities import PROVIDER_STATE_KEY
from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records

VERSION = "nico.comprehensive_scanner_stage_retention.v1"
_MARKER = "__nico_comprehensive_scanner_stage_retention_v1__"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def wrap_scanner_suite_provider(provider):
    if getattr(provider, _MARKER, False):
        return provider

    @wraps(provider)
    def wrapped(context: dict[str, Any]) -> dict[str, Any]:
        result = provider(context)
        if not isinstance(result, dict):
            return result
        if _text(result.get("status")).casefold() != "complete":
            return result

        from nico import comprehensive_native_providers as native

        # Recovery can return a completed parent before the first stage save.
        # Read the provider's exact selection without mutating the prior stages.
        scanner = result.get("scanner") if isinstance(result.get("scanner"), Mapping) else {}
        prior_id = native._scan_id(context)
        scan_id = _text(result.get("scan_id") or scanner.get("scan_id") or prior_id)
        if (not scan_id or (prior_id and scan_id != prior_id)
                or scanner.get("scan_id", scan_id) != scan_id):
            raise ValueError("scanner_stage_identity_mismatch")
        snapshot_id = native._snapshot(context).get("snapshot_id")
        commit = _text(context.get("commit_sha")).casefold()
        if not prior_id:
            stages = dict(context.get("prior_stage_results") or {})
            stages["dependency_security_static_analysis"] = result
            context = {**context, "prior_stage_results": stages}
        scan = native._scan(context)
        if (not isinstance(scan, Mapping) or scan.get("scan_id") != scan_id
                or scan.get("snapshot_match") is not True or scan.get("actual_commit_sha") != commit
                or scan.get("snapshot_commit_sha", commit) != commit
                or (snapshot_id and scan.get("snapshot_id") != snapshot_id)
                or any(scan.get(key) != context.get(key) for key in ("run_id", "customer_id", "project_id", "repository")
                       if snapshot_id or key in scan)):
            raise ValueError("scanner_stage_identity_mismatch")
        # A missing scan can echo the selected ID. Only the verified size
        # limit permits a terminal stage without retained scanner rows.
        limited = native.verified_execution_limit(scan, commit)
        status = scan.get("status", scanner.get("status") if not snapshot_id else None)
        if (status != scanner.get("status", status) or (status != "complete" and not limited)
                or (limited and scan["execution_limit"] != scanner.get("execution_limit"))):
            raise ValueError("scanner_stage_result_unavailable")
        records = compact_scanner_records(scan, commit_sha=commit)
        if not records and not limited:
            raise ValueError("scanner_stage_records_unavailable")
        output = dict(result)
        output["scanner_execution_records"] = records
        output["scanner_artifact_retention"] = {
            "version": VERSION,
            "scan_id": _text(scan.get("scan_id")) if isinstance(scan, Mapping) else "",
            "record_count": len(records),
            "verified_record_count": sum(
                item.get("verified_complete") is True for item in records
            ),
            "compact_records_only": True,
            "raw_findings_embedded": False,
            "raw_output_previews_embedded": False,
            "raw_artifact_store_reference_retained": True,
            "available_to_final_report_without_scanner_store_read": bool(records),
            "human_review_required": True,
            "client_delivery_allowed": False,
        }
        evidence = (
            deepcopy(dict(output.get("evidence")))
            if isinstance(output.get("evidence"), Mapping)
            else {}
        )
        evidence["scanner_artifact_retention"] = deepcopy(
            output["scanner_artifact_retention"]
        )
        output["evidence"] = evidence
        output["human_review_required"] = True
        output["client_delivery_allowed"] = False
        return output

    setattr(wrapped, _MARKER, True)
    setattr(wrapped, "_nico_previous", provider)
    return wrapped


def install_scanner_stage_retention(app: FastAPI) -> dict[str, Any]:
    raw = getattr(app.state, PROVIDER_STATE_KEY, None)
    if not isinstance(raw, dict):
        return {
            "status": "blocked",
            "version": VERSION,
            "bound": False,
            "applicable": True,
            "reason": "comprehensive_provider_registry_unavailable",
            "human_review_required": True,
            "client_delivery_allowed": False,
        }
    current = raw.get("scanner_suite")
    if not callable(current):
        # Unit-test and compatibility apps may intentionally install only a final-report
        # provider. Production missing-capability checks remain independently fail-closed.
        return {
            "status": "not_applicable",
            "version": VERSION,
            "bound": True,
            "applicable": False,
            "reason": "scanner_suite_provider_not_present_in_synthetic_registry",
            "compact_exact_sha_records_retained": False,
            "raw_scanner_outputs_excluded_from_run_record": True,
            "final_report_scanner_store_read_required": False,
            "human_review_required": True,
            "client_delivery_allowed": False,
        }
    wrapped = wrap_scanner_suite_provider(current)
    raw["scanner_suite"] = wrapped
    setattr(app.state, PROVIDER_STATE_KEY, raw)
    bound = raw.get("scanner_suite") is wrapped
    return {
        "status": "installed" if wrapped is not current else "already_installed",
        "version": VERSION,
        "bound": bound,
        "applicable": True,
        "compact_exact_sha_records_retained": True,
        "raw_scanner_outputs_excluded_from_run_record": True,
        "final_report_scanner_store_read_required": False,
        "human_review_required": True,
        "client_delivery_allowed": False,
    }


__all__ = [
    "VERSION",
    "install_scanner_stage_retention",
    "wrap_scanner_suite_provider",
]
