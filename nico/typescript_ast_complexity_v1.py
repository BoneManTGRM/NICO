from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections import Counter
from functools import wraps
from pathlib import Path
from statistics import mean, median
from typing import Any, Callable

from nico.node_scanner_applicability_v1 import (
    MAX_QT_TRANSLATION_BYTES,
    is_supported_qt_translation_bytes,
)

VERSION = "nico.typescript_ast_complexity.v1"
_PATCH_MARKER = "_nico_typescript_ast_complexity_v1"
AST_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "typescript_ast_metrics.cjs"
AST_TIMEOUT_SECONDS = 180
_PROTECTED_COMPILER_VERSION = "6.0.3"
_PROTECTED_COMPILER_ORIGIN = "nico_runtime_global_typescript"
PROTECTED_COMPILER_DIAGNOSTIC_KEY = "_ordinary_compiler_diagnostic"
_PROTECTED_COMPILER_FAILURES = {
    "ordinary_capture_deadline": "lease_budget_exhausted",
    "TimeoutExpired": "compiler_timeout",
    "OSError": "compiler_process_unavailable",
    "FileNotFoundError": "compiler_process_unavailable",
    "PermissionError": "compiler_process_unavailable",
    "typescript_compiler_module_not_available": "compiler_module_unavailable",
    "typescript_compiler_identity_invalid": "compiler_identity_invalid",
    "invalid_typescript_ast_json": "compiler_response_invalid",
    "invalid_typescript_ast_payload": "compiler_response_invalid",
    "typescript_ast_nonzero_exit": "compiler_process_failed",
}
TRACKED_FUNCTION_NAMES = {
    "_build_markdown",
    "_build_pdf",
    "_build_complexity",
    "build_comprehensive_report_package",
    "AssessmentWorkspace",
    "FinalReviewWorkspace",
    "FullRunPage",
    "Page",
}


def _run_typescript_ast(files: dict[str, str], *, protected: bool = False) -> dict[str, Any]:
    payload = {
        "files": {
            path: text
            for path, text in files.items()
            if path.casefold().endswith((".ts", ".tsx", ".js", ".jsx"))
        }
    }
    if not payload["files"]:
        return {"status": "complete", "analyses": [], "import_graph": {}}
    command = ("/usr/local/bin/node", str(AST_SCRIPT), "--protected-compiler") if protected else ("node", str(AST_SCRIPT))
    process_env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"} if protected else None
    try:
        encoded = json.dumps(payload, separators=(",", ":"))
        timeout = AST_TIMEOUT_SECONDS
        from nico.ordinary_requester_capture_lease_v1 import remaining_ordinary_capture_seconds

        remaining = remaining_ordinary_capture_seconds()
        if remaining is not None:
            if remaining <= 0:
                return {"status": "unavailable", "reason": "ordinary_capture_deadline", "analyses": []}
            timeout = min(timeout, remaining)
        completed = subprocess.run(
            command,
            input=encoded,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
            env=process_env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unavailable", "reason": type(exc).__name__, "analyses": []}
    try:
        result = json.loads(completed.stdout or "{}")
    except ValueError:
        return {
            "status": "failed",
            "reason": "invalid_typescript_ast_json",
            "stderr": (completed.stderr or "")[:1000],
            "analyses": [],
        }
    if not isinstance(result, dict):
        return {"status": "failed", "reason": "invalid_typescript_ast_payload", "analyses": []}
    if completed.returncode and result.get("status") == "complete":
        result["status"] = "failed"
        result["reason"] = "typescript_ast_nonzero_exit"
    return result


def _supported_qt_source_text(path: str, text: str) -> bool:
    # Acquisition retains original bytes and hashes separately. This filter
    # establishes format only for bounded UTF-8 text, never original identity.
    # U+FFFD may represent lossy decoding and cannot establish TypeScript absence.
    if not path.casefold().endswith(".ts") or "\ufffd" in text or len(text) > MAX_QT_TRANSLATION_BYTES:
        return False
    try:
        raw = text.encode("utf-8")
    except UnicodeError:
        return False
    return is_supported_qt_translation_bytes(raw)


def _partition_source_files(
    files: dict[str, str],
    base: Any,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    source_files = {path: text for path, text in files.items()
                    if base._is_source_path(path) and not _supported_qt_source_text(path, text)}
    python_files = {path: text for path, text in source_files.items() if path.casefold().endswith(".py")}
    javascript_files = {path: text for path, text in source_files.items() if path.casefold().endswith(('.js', '.jsx', '.ts', '.tsx'))}
    return source_files, python_files, javascript_files


def _require_remaining_capture_budget() -> None:
    from nico.ordinary_requester_capture_lease_v1 import remaining_ordinary_capture_seconds

    if remaining_ordinary_capture_seconds() == 0:
        raise TimeoutError("ordinary_complexity_capture_deadline")


def _collect_python_analyses(
    python_files: dict[str, str],
    base: Any,
) -> tuple[list[dict[str, Any]], list[str]]:
    analyses: list[dict[str, Any]] = []
    parse_notes: list[str] = []
    for path, text in sorted(python_files.items()):
        _require_remaining_capture_budget()
        try:
            analysis = base._analyze_python(path, text)
        except (SyntaxError, RecursionError, ValueError, OverflowError):
            analysis = {}
        if (analysis.get("status") != "analyzed" or analysis.get("path") != path
                or analysis.get("method") != "python_ast" or analysis.get("language") != "python"):
            parse_notes.append(str(analysis.get("note") or f"Could not parse {path}."))
        else:
            analyses.append(analysis)
    return analyses, parse_notes


def _typescript_ast_row_has_diagnostics(item: dict[str, Any]) -> bool:
    diagnostics = item.get("parser_diagnostic_count")
    return item.get("status") == "analyzed_with_diagnostics" or (
        type(diagnostics) is int and diagnostics > 0
    )


def _collect_javascript_analyses(
    javascript_files: dict[str, str],
    base: Any,
    *,
    protected: bool = False,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    ast_result = (_run_typescript_ast(javascript_files, protected=True) if protected
                  else _run_typescript_ast(javascript_files))
    parse_notes: list[str] = []
    if ast_result.get("status") == "complete":
        # A successful process alone does not establish compiler provenance.
        # Require the metadata emitted by scripts/typescript_ast_metrics.cjs
        # before accepting any rows for either the profile or the observer.
        version = ast_result.get("parser_version")
        if javascript_files and (ast_result.get("parser") != "typescript_compiler_api"
                or type(version) is not str
                or (protected and (version != _PROTECTED_COMPILER_VERSION
                                   or ast_result.get("compiler_origin") != _PROTECTED_COMPILER_ORIGIN))
                or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.+-]+)?", version)):
            if ast_result.get("analyses") == []:
                parse_notes.extend(
                    f"TypeScript AST output omitted {path}; no lexical substitute was used for that file."
                    for path in sorted(javascript_files)
                )
            else:
                parse_notes.append("TypeScript compiler identity unavailable.")
            return [], parse_notes, {
                "status": "failed", "reason": "typescript_compiler_identity_invalid", "analyses": [],
            }
        rows = ast_result.get("analyses")
        candidates = [
            item for item in (rows if isinstance(rows, list) else [])
            if isinstance(item, dict) and type(item.get("path")) is str and item["path"] in javascript_files
        ]
        counts = Counter(item["path"] for item in candidates)
        # An absent diagnostic ledger is not evidence of a clean parse.
        failures = ast_result.get("parse_failures")
        if isinstance(failures, list) and all(
            isinstance(row, dict) and type(row.get("path")) is str for row in failures
        ):
            failed_paths = {row["path"] for row in failures}
        else:
            failed_paths = set(javascript_files)
        ast_analyses = []
        for item in candidates:
            path = item["path"]
            if (counts[path] != 1 or item.get("method") != "typescript_compiler_ast"
                    or item.get("language") != "javascript-typescript"
                    or item.get("status") not in ("analyzed", "analyzed_with_diagnostics")):
                continue
            if _typescript_ast_row_has_diagnostics(item):
                diagnostics = item.get("parser_diagnostic_count")
                count = diagnostics if type(diagnostics) is int and diagnostics > 0 else "unreported"
                parse_notes.append(
                    f"TypeScript AST parsed {item.get('path') or '<unknown>'} with {count} diagnostics; "
                    "excluded from architecture measurement aggregates."
                )
            elif (path in failed_paths or type(item.get("parser_diagnostic_count")) is not int
                  or item["parser_diagnostic_count"] != 0):
                continue
            ast_analyses.append(item)
        ast_paths = {item["path"] for item in ast_analyses}
        for path in sorted(set(javascript_files) - ast_paths):
            parse_notes.append(f"TypeScript AST output omitted {path}; no lexical substitute was used for that file.")
        return ast_analyses, parse_notes, ast_result
    from nico.ordinary_requester_capture_lease_v1 import remaining_ordinary_capture_seconds

    fallback = []
    for path, text in sorted(javascript_files.items()):
        if remaining_ordinary_capture_seconds() == 0:
            return fallback, ["Ordinary stage deadline reached; remaining lexical review skipped."], ast_result
        row = base._analyze_javascript(path, text)
        if (row.get("status") == "analyzed" and row.get("path") == path
                and row.get("language") == "javascript-typescript"
                and row.get("method") in ("bounded_lexical_heuristic", "function_level_lexical_v2")):
            fallback.append(row)
    parse_notes.append(
        "TypeScript compiler AST analysis was unavailable; JavaScript and TypeScript metrics fell back to bounded lexical extraction for this run."
    )
    return fallback, parse_notes, ast_result


def _function_metrics(analyses: list[dict[str, Any]]) -> dict[str, Any]:
    functions = [
        item
        for analysis in analyses
        for item in analysis.get("functions") or []
        if isinstance(item, dict)
    ]
    return {
        "functions": functions,
        "complexities": [int(item.get("cyclomatic_complexity") or 0) for item in functions],
        "cognitive": [
            int(item.get("cognitive_complexity") or 0)
            for item in functions
            if item.get("cognitive_complexity") is not None
        ],
        "lengths": [int(item.get("loc") or 0) for item in functions],
        "nesting": [int(item["max_nesting"]) for item in functions if item.get("max_nesting") is not None],
        "grades": Counter(str(item.get("grade") or "unknown") for item in functions),
    }


def _tracked_function_metrics(functions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    tracked: dict[str, dict[str, Any]] = {}
    for item in functions:
        name = str(item.get("name") or "")
        if name not in TRACKED_FUNCTION_NAMES:
            continue
        candidate = {
            "name": name,
            "path": item.get("path"),
            "line": item.get("line"),
            "cyclomatic_complexity": int(item.get("cyclomatic_complexity") or 0),
            "cognitive_complexity": (
                int(item.get("cognitive_complexity") or 0)
                if item.get("cognitive_complexity") is not None
                else None
            ),
            "loc": int(item.get("loc") or 0),
            "max_nesting": int(item["max_nesting"]) if item.get("max_nesting") is not None else None,
            "grade": item.get("grade"),
            "method": item.get("method"),
        }
        existing = tracked.get(name)
        if existing is None or candidate["cyclomatic_complexity"] > int(existing.get("cyclomatic_complexity") or 0):
            tracked[name] = candidate
    return dict(sorted(tracked.items()))


def _hotspot_score(item: dict[str, Any]) -> float:
    complexity = int(item.get("cyclomatic_complexity") or 0)
    cognitive_value = int(item.get("cognitive_complexity") or 0)
    loc = int(item.get("loc") or 0)
    depth = int(item.get("max_nesting") or 0)
    return round(complexity * 3 + cognitive_value * 1.5 + min(loc, 200) / 5 + depth * 4, 1)


def _build_hotspots(functions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hotspots = [
        {**item, "hotspot_score": _hotspot_score(item)}
        for item in functions
        if int(item.get("cyclomatic_complexity") or 0) >= 11
        or int(item.get("cognitive_complexity") or 0) >= 15
        or int(item.get("loc") or 0) >= 80
        or int(item.get("max_nesting") or 0) >= 5
    ]
    return sorted(hotspots, key=lambda item: float(item.get("hotspot_score") or 0), reverse=True)


def _build_coupling(analyses: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int], list[int], list[int]]:
    fan_outs = [int(analysis.get("fan_out") or 0) for analysis in analyses]
    internal_fan_outs = [int(analysis.get("internal_fan_out") or 0) for analysis in analyses]
    fan_ins = [int(analysis.get("fan_in") or 0) for analysis in analyses]
    coupled = sorted(
        (
            {
                "path": analysis.get("path"),
                "fan_in": int(analysis.get("fan_in") or 0),
                "fan_out": int(analysis.get("fan_out") or 0),
                "internal_fan_out": int(analysis.get("internal_fan_out") or 0),
                "imports": list(analysis.get("imports") or [])[:20],
            }
            for analysis in analyses
        ),
        key=lambda item: (item["fan_in"] + item["internal_fan_out"], item["fan_out"]),
        reverse=True,
    )
    return coupled, fan_outs, internal_fan_outs, fan_ins


def _unavailable_notes(
    ast_result: dict[str, Any],
    javascript_files: dict[str, str],
    parse_notes: list[str],
    source_files: dict[str, str],
) -> list[str]:
    unavailable: list[str] = []
    if (ast_result.get("status") != "complete" and javascript_files
            and ast_result.get("reason") != "typescript_compiler_identity_invalid"):
        unavailable.append(
            "TypeScript compiler AST evidence was unavailable for this run; JavaScript and TypeScript values use bounded lexical fallback and remain review-limited."
        )
    if parse_notes:
        unavailable.append(f"{len(parse_notes)} source parser limitation(s) were retained in the architecture evidence.")
    if not source_files:
        unavailable.append("No eligible first-party source files were present in the exact-SHA source profile.")
    from nico.full_assessment_complexity_evidence import CPP_SOURCE_SUFFIXES
    if any(path.lower().endswith(CPP_SOURCE_SUFFIXES) for path in source_files):
        unavailable.append("C/C++ function complexity uses Lizard token analysis, not a compiler or security assessment. Include edges are textual; nesting, all preprocessing configurations and a successful build are not established.")
    return unavailable


def _safe_average(values: list[int], *, empty: float | None = None) -> float | None:
    return round(mean(values), 2) if values else empty


def _safe_median(values: list[int]) -> float | None:
    return round(median(values), 2) if values else None


def _safe_max(values: list[int], *, empty: int | None = None) -> int | None:
    return max(values) if values else empty


def _complexity_summary_payload(context: dict[str, Any]) -> dict[str, Any]:
    analyses = context["analyses"]
    functions = context["functions"]
    complexities = context["complexities"]
    cognitive = context["cognitive"]
    lengths = context["lengths"]
    nesting = context["nesting"]
    grades = context["grades"]
    ast_result = context["ast_result"]
    eligible_count = context["eligible_count"]
    analyzed_count = context["analyzed_count"]
    # Keep successful compiler membership separate from review-only lexical
    # metrics and from C/C++ token measurements, including in mixed profiles.
    compiler_paths = sorted(item["path"] for item in analyses if item.get("method") == "typescript_compiler_ast")
    javascript_count = sum(item.get("language") == "javascript-typescript" for item in analyses)
    high_complexity = context["high_complexity"]
    base = context["base"]
    return {
        "status": "attached" if analyses else "unavailable",
        "analyzer_version": VERSION,
        "scope": "Exact-SHA first-party source archive when available; tests, generated, distribution, dependency, vendor, minified paths, and recognized supported Qt XML in UTF-8 text are excluded.",
        "source_candidates_before_format_filter": eligible_count + len(context["qt_translation_paths"]),
        "qt_translation_files_excluded": len(context["qt_translation_paths"]),
        "qt_translation_paths_excluded": context["qt_translation_paths"],
        "format_filter_scope": "supported_qt_xml_in_utf8_text",
        "files_considered": eligible_count,
        "eligible_source_files": eligible_count,
        "files_analyzed": analyzed_count,
        "analyzed_source_paths": sorted(str(item["path"]) for item in analyses),
        # Preserve the legacy sample-completion metric. The profile, observer
        # and protected join use only the separate compiler path set for JS/TS.
        "source_coverage_percent": round(100 * analyzed_count / eligible_count, 1) if eligible_count else 0.0,
        "source_coverage_scope": "sample_analysis_including_lexical_review",
        "javascript_typescript_lexical_files_analyzed": javascript_count - len(compiler_paths),
        "python_files_analyzed": sum(item.get("language") == "python" for item in analyses),
        "javascript_typescript_files_analyzed": javascript_count,
        "cpp_files_analyzed": sum(item.get("language") == "c-cpp" for item in analyses),
        "cpp_analysis_method": "lizard_token_function_analysis" if any(item.get("language") == "c-cpp" for item in analyses) else None,
        "cpp_build_verified": False,
        "typescript_ast_files_analyzed": len(compiler_paths),
        "typescript_ast_analyzed_paths": compiler_paths,
        "typescript_ast_status": ast_result.get("status") or "unavailable",
        "typescript_parser_version": ast_result.get("parser_version") or "unavailable",
        "source_parse_limitations": len(context["parse_notes"]),
        "total_source_loc": sum(int(item.get("source_loc") or 0) for item in analyses),
        "functions_measured": len(functions),
        "tracked_function_metrics": context["tracked"],
        "tracked_function_metrics_are_exact_sha": True,
        "average_cyclomatic_complexity": _safe_average(complexities),
        "median_cyclomatic_complexity": _safe_median(complexities),
        "p90_cyclomatic_complexity": base._percentile(complexities, 0.90),
        "maximum_cyclomatic_complexity": _safe_max(complexities),
        "average_cognitive_complexity": _safe_average(cognitive),
        "maximum_cognitive_complexity": _safe_max(cognitive),
        "complexity_grades": dict(sorted(grades.items())),
        "high_complexity_functions": high_complexity,
        "very_high_complexity_functions": sum(value >= 21 for value in complexities),
        "high_complexity_ratio": round(high_complexity / len(functions), 4) if functions else None,
        "average_function_loc": _safe_average(lengths),
        "median_function_loc": _safe_median(lengths),
        "long_functions": sum(value >= 80 for value in lengths),
        "deep_nesting_functions": sum(value >= 5 for value in nesting) if nesting else None,
        "maximum_nesting": _safe_max(nesting),
        "nesting_measured_functions": len(nesting),
    }


def _import_graph_evidence(ast_result: dict[str, Any], paths: set[str]) -> dict[str, Any]:
    """Project complete parser graph observations; absence never means no cycles."""
    result = {
        "import_graph_status": "unavailable",
        "import_graph_scope": "Supplied JavaScript/TypeScript static import graph only; not whole-repository or runtime architecture. Cycles contain multiple files; self-import cycles are not enumerated.",
        "strongly_connected_components": None,
        "cyclic_components": None,
        "files_in_import_cycles": None,
    }
    graph = ast_result.get("import_graph")
    analyses = ast_result.get("analyses")
    if ast_result.get("status") != "complete" or not isinstance(graph, dict) or not graph:
        return result
    if (not isinstance(analyses, list) or len(analyses) != len(paths)
            or any(not isinstance(row, dict) or not isinstance(row.get("path"), str) for row in analyses)
            or {row.get("path") for row in analyses} != paths
            or ast_result.get("parse_failures") != []
            or any(row.get("status") != "analyzed" or row.get("method") != "typescript_compiler_ast"
                   or type(row.get("parser_diagnostic_count")) is not int
                   or row["parser_diagnostic_count"] != 0 for row in analyses)):
        result["import_graph_status"] = "partial"
        return result
    nodes, edges, components = (graph.get(key) for key in ("nodes", "edges", "strongly_connected_components"))
    cycles, members = graph.get("cyclic_components"), graph.get("files_in_cycles")
    if (any(type(n) is not int or n < 0 for n in (nodes, edges, components))
            or nodes != len(paths) or not (1 <= components <= nodes if nodes else components == edges == 0)
            or not isinstance(cycles, list) or not isinstance(members, list)):
        return result
    seen: set[str] = set()
    for cycle in cycles:
        if (not isinstance(cycle, list) or len(cycle) < 2
                or any(not isinstance(path, str) or path not in paths for path in cycle)
                or len(set(cycle)) != len(cycle) or seen.intersection(cycle)):
            return result
        seen.update(cycle)
    if (len(cycles) > components or members != sorted(seen)
            or components != len(cycles) + nodes - len(seen) or edges < len(seen)):
        return result
    return {**result, "import_graph_status": "measured",
            "strongly_connected_components": components,
            "cyclic_components": cycles[:20], "files_in_import_cycles": members[:100]}


def _complexity_architecture_payload(context: dict[str, Any]) -> dict[str, Any]:
    fan_outs = context["fan_outs"]
    internal_fan_outs = context["internal_fan_outs"]
    fan_ins = context["fan_ins"]
    ast_result = context["ast_result"]
    return {
        "import_edges": sum(fan_outs),
        "internal_import_edges": sum(internal_fan_outs),
        "average_fan_out": _safe_average(fan_outs, empty=0.0),
        "maximum_fan_out": _safe_max(fan_outs, empty=0),
        "average_fan_in": _safe_average(fan_ins, empty=0.0),
        "maximum_fan_in": _safe_max(fan_ins, empty=0),
        **_import_graph_evidence(ast_result, set(context["javascript_files"])),
        "top_coupled_files": context["coupled"][:25],
        "hotspots": context["hotspots"][:50],
        "duplicate_evidence": context["base"]._duplicate_evidence(context["source_files"]),
        "parse_notes": context["parse_notes"][:30],
        "unavailable_data_notes": _unavailable_notes(
            ast_result,
            context["javascript_files"],
            context["parse_notes"],
            context["source_files"],
        ),
        "threshold_contract": {
            "per_function_cyclomatic_target": 20,
            "module_residual_complexity_target": 40,
            "maximum_nesting_target": 4,
            "thresholds_do_not_hide_or_rescore_existing_findings": True,
        },
        "retention_note": "Only numeric summaries, paths, line numbers, import names, graph edges, and bounded fingerprints are retained; source contents are not stored in this evidence object.",
        "guardrail": "Architecture metrics describe the exact-SHA first-party source profile. Parser limitations and coverage remain explicit and cannot be converted into clean evidence.",
        "human_review_required": True,
    }


def _measured_complexity_payload(context, javascript_analyses, record_analyzed_input):
    source_files = context["source_files"]
    analyses = context["analyses"]
    ast_result = context["ast_result"]
    from nico.source_function_measurements_v1 import KEY, build_optional_measurements
    # Keep recovery rows in the per-file contract as partial, not missing.
    # The calibrated lexical collector also emits module residuals with a
    # distinct method. Keep those review metrics above, but pass only their
    # unsupported file provenance to the function measurement contract.
    measurement_analyses = [
        {key: item[key] for key in ("path", "language", "method", "status")}
        if item.get("method") == "function_level_lexical_v2" else item
        for item in analyses
    ]
    measurement_analyses.extend(item for item in javascript_analyses if _typescript_ast_row_has_diagnostics(item))
    measurements = build_optional_measurements(source_files, measurement_analyses, ast_result)
    from nico.source_function_collection_v1 import KEY_COLLECTION, collect_contract
    result = {**_complexity_summary_payload(context), **_complexity_architecture_payload(context), KEY: measurements}
    if isinstance(measurements, dict) and measurements.get('status') != 'unavailable':
        try:
            result[KEY_COLLECTION] = collect_contract(source_files, measurement_analyses, ast_result, measurements)
        except ValueError:
            # Optional conformance proof cannot change legacy observations/acceptance.
            pass
    if record_analyzed_input is not None:
        from nico.repository_profile_coverage_v1 import PROTECTED_COMPILER_KEY, successful_coverage_paths

        candidate_count = len(context["javascript_files"])
        measured_count = result["typescript_ast_files_analyzed"]
        if not candidate_count:
            state = "not_applicable"
        elif ast_result.get("status") != "complete":
            reason = ast_result.get("reason")
            state = _PROTECTED_COMPILER_FAILURES.get(
                reason if type(reason) is str else "", "compiler_result_unavailable",
            )
        else:
            state = "complete" if measured_count == candidate_count else "incomplete_compiler_rows"
        # The collector removes this before persisting complexity evidence.
        # No raw compiler output, file names, or input text enter the audit.
        result[PROTECTED_COMPILER_DIAGNOSTIC_KEY] = {
            "status": state, "compiler_input_files": candidate_count, "compiler_success_files": measured_count,
        }
        if result["typescript_ast_files_analyzed"]:
            result[PROTECTED_COMPILER_KEY] = {
                "schema": PROTECTED_COMPILER_KEY,
                "origin": ast_result["compiler_origin"],
                "version": ast_result["parser_version"],
                "analyzed_files": result["typescript_ast_files_analyzed"],
            }
        for path in sorted(successful_coverage_paths(result, set(result["analyzed_source_paths"]))):
            record_analyzed_input(path, hashlib.sha256(source_files[path].encode("utf-8")).hexdigest())
    return result


def _build_complexity(
    files: dict[str, str], *,
    record_analyzed_input: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    from nico import full_assessment_complexity_evidence as base

    source_files, python_files, javascript_files = _partition_source_files(files, base)
    python_analyses, python_notes = _collect_python_analyses(python_files, base)
    javascript_analyses, javascript_notes, ast_result = _collect_javascript_analyses(
        javascript_files, base, protected=record_analyzed_input is not None,
    )
    measured_javascript = [item for item in javascript_analyses if not _typescript_ast_row_has_diagnostics(item)]
    analyses = [*python_analyses, *measured_javascript]
    parse_notes = [*python_notes, *javascript_notes]
    for path, text in sorted(source_files.items()):
        if path.lower().endswith(base.CPP_SOURCE_SUFFIXES):
            _require_remaining_capture_budget()
            analysis = base._analyze_cpp(path, text)
            if (analysis.get("status") == "analyzed" and analysis.get("path") == path
                    and analysis.get("language") == "c-cpp"
                    and analysis.get("method") == "lizard_token_function_analysis"):
                analyses.append(analysis)
            else:
                parse_notes.append(analysis.get("note") or f"Could not measure {path}.")
    _require_remaining_capture_budget()
    metrics = _function_metrics(analyses)
    functions = metrics["functions"]
    complexities = metrics["complexities"]
    coupling_analyses = analyses
    if ast_result.get("status") == "complete" and len(measured_javascript) != len(javascript_files):
        # The compiler calculates fan-in before quarantine. Rebuild incoming
        # edges using only imports observed in diagnostic-free source rows.
        javascript_fan_in = Counter(target for item in measured_javascript for target in item.get("internal_imports", []))
        coupling_analyses = [
            {**item, "fan_in": javascript_fan_in[item["path"]]}
            if item.get("method") == "typescript_compiler_ast" else item
            for item in analyses
        ]
    coupled, fan_outs, internal_fan_outs, fan_ins = _build_coupling(coupling_analyses)
    context = {
        **metrics,
        "base": base,
        "source_files": source_files,
        "qt_translation_paths": sorted(path for path in files
                                       if base._is_source_path(path) and path not in source_files),
        "javascript_files": javascript_files,
        "analyses": analyses,
        "parse_notes": parse_notes,
        "ast_result": ast_result,
        "tracked": _tracked_function_metrics(functions),
        "hotspots": _build_hotspots(functions),
        "coupled": coupled,
        "fan_outs": fan_outs,
        "internal_fan_outs": internal_fan_outs,
        "fan_ins": fan_ins,
        "eligible_count": len(source_files),
        "analyzed_count": len(analyses),
        "high_complexity": sum(value >= 11 for value in complexities),
    }
    return _measured_complexity_payload(context, javascript_analyses, record_analyzed_input)


def install_typescript_ast_complexity_v1() -> dict[str, Any]:
    from nico import full_assessment_complexity_evidence as complexity
    from nico import snapshot_repository_evidence as snapshot

    current: Callable[[dict[str, str]], dict[str, Any]] = complexity.collect_complexity_evidence
    if getattr(current, _PATCH_MARKER, False):
        return {"status": "already_installed", "version": VERSION}

    @wraps(current)
    def collect(
        files: dict[str, str], *,
        record_analyzed_input: Callable[[str, str], None] | None = None,
    ) -> dict[str, Any]:
        if record_analyzed_input is None:
            return _build_complexity(files)
        return _build_complexity(files, record_analyzed_input=record_analyzed_input)

    setattr(collect, _PATCH_MARKER, True)
    complexity.collect_complexity_evidence = collect
    snapshot.collect_complexity_evidence = collect
    return {
        "status": "installed",
        "version": VERSION,
        "typescript_compiler_ast": True,
        "cyclomatic_complexity": True,
        "cognitive_complexity": True,
        "nesting_depth": True,
        "fan_in_fan_out": True,
        "import_cycles_and_scc": True,
        "duplication": True,
        "explicit_source_coverage": True,
        "tracked_function_metrics": True,
    }


__all__ = ["VERSION", "install_typescript_ast_complexity_v1"]
