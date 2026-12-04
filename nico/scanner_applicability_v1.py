from __future__ import annotations

from nico.report_json_copy import deepcopy, copy_with_tree_ownership
import re
from collections.abc import Mapping
from typing import Any

VERSION = "nico.scanner-applicability.v2"
_NOT_APPLICABLE = "not_applicable"
_NODE_MANIFEST_NAMES = {
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
}
_PYTHON_MANIFEST_NAMES = {
    "requirements.txt",
    "pyproject.toml",
    "poetry.lock",
    "pipfile",
    "pipfile.lock",
}
_SKIP_SIGNAL_KEYS = {
    "scanner_execution_records",
    "completed_scanner_records",
    "incomplete_scanner_records",
    "not_applicable_scanner_records",
    "requested_scanner_records",
    "findings",
    "unavailable",
    "unavailable_data_notes",
    "failure_reason",
    "failure_or_unavailable_reason",
    "reason",
    "error",
    "stderr",
    "stdout",
    "markdown",
    "html",
    "pdf_base64",
}
_NEGATIVE_PATH_CONTEXT = (
    "not found",
    "not present",
    "does not exist",
    "did not exist",
    "unavailable",
    "missing",
    "no readable",
    "could not be read",
    "was not installed",
)


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _scanner_name(value: Any) -> str:
    normalized = _text(value).casefold().replace("_", "-")
    return {
        "npm audit": "npm-audit",
        "pip audit": "pip-audit",
        "osv": "osv-scanner",
        "tsc": "typescript",
        "truffle-hog": "trufflehog",
    }.get(normalized, normalized)


def _is_repository_path_key(normalized_key: str) -> bool:
    return normalized_key in {
        "path", "paths", "file", "files", "filename", "filenames",
        "tree", "root_items", "top_level_items", "deployment_manifests", "location",
    } or normalized_key.endswith(("_path", "_paths", "_file", "_files"))


def _repository_path_strings(value: Any, *, key: str = "", depth: int = 0,
                             preserve_identity: bool = False) -> list[str]:
    """Collect positive repository path evidence without reading scanner errors as files."""

    if depth > 7:
        return []
    normalized_key = str(key or "").casefold()
    if normalized_key in _SKIP_SIGNAL_KEYS:
        return []
    if isinstance(value, Mapping):
        output: list[str] = []
        for child_key, item in value.items():
            output.extend(_repository_path_strings(item, key=str(child_key), depth=depth + 1,
                                                   preserve_identity=preserve_identity))
        return output
    if isinstance(value, (list, tuple, set)):
        output: list[str] = []
        for item in value:
            output.extend(_repository_path_strings(item, key=key, depth=depth + 1,
                                                   preserve_identity=preserve_identity))
        return output
    if not isinstance(value, str):
        return []

    # Exact string leaves under descriptive keys cannot be repository paths.
    # Reject them before normalizing large literal evidence; container traversal
    # and subclass/custom-value behavior above remain unchanged.
    if type(value) is str and type(normalized_key) is str:
        path_like_key = _is_repository_path_key(normalized_key)
        if not path_like_key:
            return []

    # Git identities retain whitespace/punctuation; legacy presentation cleanup
    # is deferred until after exact Qt exclusion. Custom values retain prior behavior.
    exact_identity = preserve_identity and type(value) is str
    text = (value if exact_identity else _text(value)).replace("\\", "/")
    # Preserve legacy error-context detection without changing the path identity.
    lowered = _text(text).casefold()
    # Marker words (for example missing.ts) are legal observed Git identities.
    if not exact_identity and any(marker in lowered for marker in _NEGATIVE_PATH_CONTEXT):
        return []

    path_like_key = _is_repository_path_key(normalized_key)
    # Report definitions and recommendations may mention supported suffixes or
    # example filenames. Those descriptions are not observed repository inputs.
    if not path_like_key:
        return []
    return [text if exact_identity else text.strip("`'\" ,.;:()[]{}")]


def cppcheck_receipt_matches_report(canonical: Mapping[str, Any], row: Mapping[str, Any], *,
                                   require_scanner_observation: bool = True) -> bool:
    """Match a retained worker receipt to its report, independently of build or test results."""
    identity = canonical.get("identity")
    worker = row.get("worker_provenance")
    if not isinstance(identity, Mapping) or not isinstance(worker, Mapping):
        return False
    binding = worker.get("identity")
    digest = row.get("raw_artifact_sha256")
    if (not isinstance(binding, Mapping) or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None or digest != worker.get("receipt_sha256")):
        return False
    # Older reports contain only run and revision. Require the receipt's full scope
    # and reject a conflict with any scope explicitly supplied by the report or row.
    for field, receipt_field in (("repository", "repository_id"), ("project_id", "project_id"), ("customer_id", "customer_id")):
        expected = binding.get(receipt_field)
        if not expected or any(field in source and source[field] != expected for source in (identity, row)):
            return False
    child = canonical.get("cpp_worker_child")
    child_identity = child.get("identity") if isinstance(child, Mapping) else None
    expected_scans = (identity.get("scan_id"), child_identity.get("scan_id") if isinstance(child_identity, Mapping) else None)
    return (
        (row.get("scanner_name") or row.get("tool")) == "cppcheck"
        and (not require_scanner_observation or row.get("execution_observed_for_this_report") is True)
        and all(row.get(field) is True for field in (
            "current_run", "exact_commit_match", "raw_artifact_retention_complete",
        ))
        and bool(identity.get("run_id")) and identity["run_id"] == row.get("run_id") == binding.get("run_id")
        and isinstance(identity.get("commit_sha"), str) and re.fullmatch(r"[0-9a-f]{40}", identity["commit_sha"]) is not None
        and identity["commit_sha"] == row.get("commit_sha") == binding.get("revision")
        and bool(row.get("scan_id")) and row["scan_id"] == binding.get("scan_id")
        and all(not expected or expected == row["scan_id"] for expected in expected_scans)
    )


def _bound_cppcheck_targets(canonical: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    from nico.assessment_cpp_full_project_report import SUPPORTED_PROFILES

    coverage = row.get("cppcheck_source_coverage")
    count = coverage.get("observed_target_count") if isinstance(coverage, Mapping) else None
    if type(count) is not int or count <= 0 or not cppcheck_receipt_matches_report(canonical, row):
        return False
    profile = row["worker_provenance"].get("profile")
    return isinstance(profile, str) and profile in SUPPORTED_PROFILES


def _repository_signals(canonical: Mapping[str, Any]) -> dict[str, bool]:
    paths = [item.replace("\\", "/") for item in _repository_path_strings(canonical, preserve_identity=True)]
    # A complete, source-bound inventory may establish that a .ts path is Qt XML.
    # Exclude only those exact observed paths; unknown TypeScript still conflicts
    # with a claimed empty inventory and remains required/unproven.
    from nico.node_scanner_applicability_v1 import valid_input_inventory
    cpp_targets = False
    translations: set[str] = set()
    for record in _record_list(canonical):
        inventory = record.get('applicability_evidence')
        commit = str(record.get('commit_sha') or record.get('target_commit_sha') or '')
        name = _scanner_name(record.get('scanner_name') or record.get('tool'))
        if name == "cppcheck" and _bound_cppcheck_targets(canonical, record):
            cpp_targets = True
        if name == 'typescript' and valid_input_inventory(inventory, commit):
            translations.update(item['path'].replace('\\', '/')
                                for item in inventory.get('qt_translation_files', []))
    # Git path identity is case-sensitive; classify names only after exact exclusion.
    paths = [_text(path).strip("`'\" ,.;:()[]{}").casefold()
             for path in paths if path not in translations]
    basenames = [path.rsplit("/", 1)[-1] for path in paths]
    node_manifest = any(name in _NODE_MANIFEST_NAMES for name in basenames)
    node_source = any(path.endswith((".js", ".jsx", ".ts", ".tsx")) for path in paths)
    # Frozen report views can omit their source path inventory. A verified native
    # ESLint target is positive Node source evidence even in that bounded view;
    # absence of a lockfile must not erase it.
    for record in _record_list(canonical):
        provenance = record.get("execution_provenance") or {}
        coverage = provenance.get("coverage") if isinstance(provenance, Mapping) else None
        coverage = coverage if isinstance(coverage, Mapping) else {}
        count = coverage.get("reported_target_count")
        if (
            _scanner_name(record.get("scanner_name") or record.get("tool")) == "eslint"
            and record.get("completed") is True
            and record.get("exact_commit_match") is True
            and coverage.get("status") == "reported_native_targets"
            and type(count) is int and count > 0
        ):
            node_source = True
    python_manifest = any(name in _PYTHON_MANIFEST_NAMES or
        (name.startswith("requirements") and name.endswith((".txt", ".in"))) for name in basenames)
    python_source = any(path.endswith(".py") for path in paths)
    return {
        "node_manifest": node_manifest,
        "node_source": node_source,
        "typescript_source": any(path.endswith((".ts", ".tsx", ".mts", ".cts")) for path in paths),
        "typescript_config": any(name.startswith(("tsconfig", "jsconfig")) and name.endswith(".json") for name in basenames),
        "python_manifest": python_manifest,
        "python_source": python_source,
        "cpp_source": cpp_targets or any(path.endswith(('.c', '.cc', '.cpp', '.cxx', '.h', '.hh', '.hpp', '.hxx')) for path in paths),
    }


def _reason(record: Mapping[str, Any]) -> str:
    return _text(
        record.get("applicability_reason")
        or record.get("failure_reason")
        or record.get("failure_or_unavailable_reason")
        or record.get("reason")
        or record.get("error")
        or record.get("stderr")
    )


def _normalize_record(
    raw: Mapping[str, Any],
    signals: Mapping[str, bool],
    report_commit: str | None = None,
) -> dict[str, Any]:
    """Derive applicability from inputs, independently of execution outcome."""
    from nico.node_scanner_applicability_v1 import justified_inapplicability, valid_input_inventory
    from nico.scanner_package_inventory_v1 import justified_no_packages

    record = deepcopy(dict(raw))
    scanner = _scanner_name(record.get("scanner_name") or record.get("tool") or record.get("scanner"))
    record["scanner_name"] = scanner
    state = _text(record.get("execution_state") or record.get("state") or record.get("status")).casefold().replace("-", "_")
    execution = {"completed": "complete", "completed_with_findings": "complete",
                 "timeout": "timed_out"}.get(state, state or "unavailable")
    legacy_inapplicable = state in {_NOT_APPLICABLE, "not_required", "inapplicable"}
    if legacy_inapplicable:
        execution = "not_requested" if record.get("execution_observed") is False else "unavailable"
    inventory = record.get("applicability_evidence")
    row_commit = str(record.get("commit_sha") or record.get("target_commit_sha") or "")
    # A retained observation can prove native input presence or absence only for
    # the assessed snapshot. A stale row may carry a perfectly valid inventory.
    if scanner == "cppcheck" and report_commit is not None and report_commit != row_commit:
        inventory = None
    absent = justified_inapplicability(inventory, scanner, row_commit)
    if scanner == "osv-scanner":
        absent = justified_no_packages(inventory, str(record.get("commit_sha") or record.get("target_commit_sha") or ""))
    positive = {
        "pip-audit": signals.get("python_manifest") or signals.get("python_source"),
        "bandit": signals.get("python_source"),
        "cppcheck": signals.get("cpp_source"),
        "npm-audit": signals.get("node_manifest"),
        "eslint": signals.get("node_source"),
        "typescript": signals.get("typescript_source") or signals.get("typescript_config"),
        "semgrep": signals.get("python_source") or signals.get("node_source"),
        "osv-scanner": signals.get("python_manifest") or signals.get("node_manifest"),
        # History scanners apply to the exact Git snapshot, independent of language.
        "gitleaks": record.get("exact_commit_match") is True,
        "trufflehog": record.get("exact_commit_match") is True,
    }.get(scanner, False)
    if valid_input_inventory(inventory, str(record.get("commit_sha") or record.get("target_commit_sha") or "")):
        field = {"npm-audit": "node_dependency_paths", "typescript": "typescript_input_paths", "pip-audit": "python_input_paths", "cppcheck": "cpp_input_paths", "eslint": "eslint_source_paths"}.get(scanner)
        if field and isinstance(inventory.get(field), list) and inventory[field]:
            positive = True
    conflicting = bool(absent and positive)
    if conflicting:
        absent = positive = False
        applicability = "applicability_unproven"
        reason = "Retained supported inputs conflict with the complete-input-absence observation."
    elif absent:
        applicability = "not_applicable"
        reason = _text(record.get("applicability_reason")) or "Complete source-bound inventory contains no inputs supported by this scanner."
        if legacy_inapplicable and record.get("execution_observed_for_this_report") is False:
            execution = "not_requested"
    elif positive:
        applicability = "applicable"
        reason = "Retained repository inputs intersect the configured scanner capability."
    else:
        applicability = "applicability_unproven"
        reason = "Retained input evidence does not establish scanner applicability or complete absence of supported inputs."
    record.update(
        applicability_state=applicability,
        applicability_reason=reason,
        applicable=False if absent else True if positive else None,
        evidence_required=not absent,
        execution_state=execution,
        execution_reason=_text(record.get("execution_reason") or raw.get("failure_reason")
            or raw.get("failure_or_unavailable_reason") or raw.get("reason") or raw.get("error")),
    )
    if absent or legacy_inapplicable:
        # Do not grant execution credit to an inventory observation or an
        # unsupported historical inapplicability assertion.
        record.update(completed=False, verified=False, verified_complete=False,
                      verified_for_this_report=False)
        if legacy_inapplicable and not absent:
            record.setdefault("prior_applicability_reason", _reason(raw))
            record.update(state="unavailable", status="unavailable")
    return record


def _record_list(canonical: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    assessment = canonical.get("assessment") if isinstance(canonical.get("assessment"), Mapping) else {}
    candidates = (
        canonical.get("requested_scanner_records"),
        canonical.get("scanner_execution_records"),
        assessment.get("requested_scanner_records"),
        assessment.get("scanner_execution_records"),
    )
    for candidate in candidates:
        if isinstance(candidate, list):
            return [item for item in candidate if isinstance(item, Mapping)]
    return []


def normalize_scanner_applicability_canonical(value: Mapping[str, Any]) -> dict[str, Any]:
    """Separate technology-inapplicable analyzers from missing execution evidence.

    This projection never grants completion or verification credit. It converts only
    an explicit repository-technology mismatch into a machine-readable
    ``not_applicable`` state. Missing binaries, timeouts, malformed output, missing
    configuration in an otherwise applicable project, and applicable-tool failures
    remain unavailable or failed.
    """

    canonical, owned_tree = copy_with_tree_ownership(dict(value))
    signals = _repository_signals(canonical)
    identity = canonical.get("identity")
    report_commit = identity.get("commit_sha") if isinstance(identity, Mapping) else None
    records = [_normalize_record(item, signals, report_commit) for item in _record_list(canonical)]

    required = [item for item in records if item.get("applicable") is not False]
    applicable = [item for item in records if item.get("applicable") is True]
    unproven = [item for item in records if item.get("applicable") is None]
    not_applicable = [item for item in records if item.get("applicable") is False]
    completed = [item for item in applicable if item.get("completed") is True]
    incomplete = [item for item in applicable if item.get("completed") is not True]

    # Required execution includes applicability-unproven scanners. Preserve that
    # unresolved dimension without inventing failed or incomplete execution.
    canonical["requested_scanner_records"] = deepcopy(records)
    canonical["scanner_execution_records"] = deepcopy(required)
    canonical["not_applicable_scanner_records"] = deepcopy(not_applicable)
    # Reuse only a private, unaliased JSON subtree; opaque/aliased inputs retain
    # the historical independent copy and its isolation semantics.
    assessment = (
        canonical["assessment"]
        if owned_tree and type(canonical.get("assessment")) is dict
        else deepcopy(dict(canonical.get("assessment") or {}))
    )
    assessment["requested_scanner_records"] = deepcopy(records)
    assessment["scanner_execution_records"] = deepcopy(required)
    assessment["completed_scanner_records"] = deepcopy([r for r in required if r.get("completed") is True])
    assessment["incomplete_scanner_records"] = deepcopy([r for r in required if r.get("completed") is not True])
    assessment["not_applicable_scanner_records"] = deepcopy(not_applicable)
    assessment["scanner_applicability_summary"] = {
        "version": VERSION,
        "repository_signals": dict(signals),
        "requested_scanners": len(records),
        "applicable_scanners": len(applicable),
        "completed_applicable_scanners": len(completed),
        "incomplete_applicable_scanners": len(incomplete),
        "not_applicable_scanners": len(not_applicable),
        "applicability_unproven_scanners": len(unproven),
        "applicability_unproven_tools": [item.get("scanner_name") for item in unproven],
        "not_applicable_tools": [item.get("scanner_name") for item in not_applicable],
        "not_applicable_receives_completion_credit": False,
        "unavailable_reserved_for_applicable_missing_evidence": False,
        "unavailable_does_not_establish_applicability": True,
    }
    canonical["assessment"] = assessment

    contract = deepcopy(dict(canonical.get("v2_pipeline_contract") or {}))
    contract.update(
        {
            "scanner_applicability_version": VERSION,
            "requested_scanner_population_retained": True,
            "not_applicable_separate_from_unavailable": True,
            "not_applicable_separate_from_completed": True,
            "applicable_missing_evidence_remains_fail_closed": True,
        }
    )
    canonical["v2_pipeline_contract"] = contract
    return canonical


def scanner_execution_summary(records: list[Mapping[str, Any]], *, spanish: bool = False) -> str:
    """Describe the two retained dimensions without renaming unknown inputs applicable."""
    if not records:
        return ("Las poblaciones de aplicabilidad y ejecución de analizadores no están verificadas." if spanish
            else "Scanner applicability and execution populations are unverified.")
    required = [r for r in records if r.get("applicable") is not False]
    completed = [r for r in required if r.get("completed") is True]
    complete = len(completed)
    applicable = sum(r.get("applicable") is True for r in required)
    unproven = len(required) - applicable
    excluded = len(records) - len(required)
    retained_ci = sum(
        r.get("scanner_name") == "typescript"
        and r.get("execution_source") == "authenticated_nico_postbuild_ci"
        and r.get("metadata_authenticated") is True
        and r.get("verified_for_this_report") is True
        and r.get("raw_artifact_retention_complete") is True
        and r.get("output_capture_complete") is True
        and r.get("execution_observed_for_this_report") is False
        and r.get("current_run") is False
        and r.get("ci_source_sha") == r.get("commit_sha")
        and isinstance(r.get("commit_sha"), str)
        and re.fullmatch(r"[0-9a-f]{40}", r["commit_sha"]) is not None
        for r in completed
    )
    fresh = sum(r.get("execution_observed_for_this_report") is True
                and r.get("current_run") is True
                and r.get("execution_source") != "authenticated_nico_postbuild_ci" for r in completed)
    unspecified = complete - retained_ci - fresh
    has_retained_origin = any(r.get("execution_source") == "authenticated_nico_postbuild_ci"
                              for r in completed)
    if not has_retained_origin:
        if spanish:
            return (f"Se completaron {complete} de {len(required)} ejecuciones requeridas de analizadores. "
                    f"Aplicabilidad establecida: {applicable}; aplicabilidad no comprobada: {unproven}; no aplicables: {excluded}.")
        return (f"{complete} of {len(required)} required scanner executions completed. "
                f"Applicability established: {applicable}; applicability unproven: {unproven}; not applicable: {excluded}.")
    if spanish:
        summary = (f"Se acreditaron {complete} de {len(required)} analizadores requeridos con evidencia de ejecución. "
                   f"Aplicabilidad establecida: {applicable}; aplicabilidad no comprobada: {unproven}; no aplicables: {excluded}.")
        return summary + (f" Origen de las ejecuciones acreditadas: {fresh} de esta evaluación; "
                          f"{retained_ci} de CI autenticada anterior; {unspecified} de origen no especificado."
                          if retained_ci else "")
    summary = (f"{complete} of {len(required)} required analyzers have completed execution evidence. "
               f"Applicability established: {applicable}; applicability unproven: {unproven}; not applicable: {excluded}.")
    return summary + (f" Completed execution provenance: {fresh} from this assessment; "
                      f"{retained_ci} from retained authenticated CI; {unspecified} unspecified."
                      if retained_ci else "")


def normalize_scanner_applicability_package(package: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(package))
    canonical = result.get("json") if isinstance(result.get("json"), Mapping) else {}
    canonical = normalize_scanner_applicability_canonical(canonical)
    result["json"] = canonical
    result["scanner_applicability"] = deepcopy(
        (canonical.get("assessment") or {}).get("scanner_applicability_summary") or {}
    )
    return result


__all__ = [
    "VERSION",
    "normalize_scanner_applicability_canonical",
    "normalize_scanner_applicability_package",
]
