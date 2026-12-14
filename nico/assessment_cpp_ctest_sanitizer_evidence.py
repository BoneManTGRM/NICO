"""Reconstruct CTest-only ASan and UBSan evidence from retained native operations."""
from __future__ import annotations

from collections import Counter
import hashlib
import re
from xml.etree.ElementTree import ParseError

from nico.assessment_cpp_configure_first_contract import ctest_sanitizer_scope
from nico.assessment_cpp_full_project import _database, _discovery, _json, _names
from nico.assessment_cpp_native_tests import validate_evidence
from nico.assessment_cpp_runtime_execution import (
    _completed_sanitizer_test_failure, _junit, _ok, _output, _retained_file_bytes,
)
from nico.assessment_cpp_runtime_scope import _safe_path
from nico.assessment_worker_jobs import MAX_CPP_ARTIFACT_RAW_BYTES
from nico.assessment_worker_receipts import canonical_bytes


_KINDS = ("address", "undefined")
_OP_FIELDS = {"id", "argv", "user", "environment", "workdir", "exit_code", "timed_out",
              "output_truncated", "duration_ms", "output", "output_sha256"}


def _require(condition):
    if not condition:
        raise ValueError("worker_ctest_sanitizer_evidence_invalid")


def _digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def derive_ctest_sanitizer_plan(targets, scope):
    _require(isinstance(scope, dict) and canonical_bytes(scope) == canonical_bytes(ctest_sanitizer_scope()))
    _require(isinstance(targets, dict) and 0 < len(targets) <= 20000 and "CMakeLists.txt" in targets
             and all(_safe_path(path) and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                     for path, digest in targets.items()))
    return {"schema": "nico.cpp-ctest-sanitizer-plan.v1", "source_population_sha256": _digest(targets),
            "total_seconds": scope["total_seconds"],
            "sanitizers": {"kinds": list(_KINDS), "parallel": scope["parallel"],
                           "build_seconds": scope["sanitizer_build_seconds"],
                           "test_seconds": scope["sanitizer_test_seconds"],
                           "test_case_seconds": scope["sanitizer_test_case_seconds"]}}


def _operation_bytes(row, spec):
    _require(isinstance(row, dict) and set(row) == _OP_FIELDS
             and row["id"] == spec["id"] and row["argv"] == spec["argv"]
             and row["user"] == spec.get("user") and row["workdir"] == spec.get("workdir")
             and row["environment"] == spec.get("environment", {})
             and type(row["exit_code"]) is int and -255 <= row["exit_code"] <= 255
             and type(row["timed_out"]) is bool and type(row["output_truncated"]) is bool
             and type(row["duration_ms"]) is int and 0 <= row["duration_ms"] <= spec["seconds"] * 1000 + 2000)
    return _output(row, spec["limit"])


def _replay_milliseconds(replay):
    # These nested operations are serial and already schema-validated by validate_evidence.
    operations = [replay["snapshot_operation"]]
    for inspected in replay["inspections"]:
        operations.extend((inspected["nm"], inspected["dynamic"]))
    for test in replay["tests"]:
        operations.extend(test.get(k) for k in ("before", "probe", "execution", "after"))
    return sum(row["duration_ms"] for row in operations if row is not None)


def _build_path(argument, build_dir):
    # CMake spells generated sources, build outputs and include directories
    # relative to each configuration's own build root. Keep all other bytes.
    for prefix in ("", "-I", "-L", "-isystem", "-iquote"):
        root = prefix + build_dir
        if argument == root or argument.startswith(root + "/"):
            return ("configuration-root", prefix, argument[len(root):])
    return argument


def _population(contexts, kind=None):
    from nico.assessment_cpp_ctest_sanitizers import instrumentation_flags

    build_dir = contexts["build_directory"]
    flags = instrumentation_flags(kind) if kind else []
    result = Counter()
    for row in contexts["contexts"]:
        args = list(row["arguments"])
        if kind:
            index = args.index(flags[0])
            _require(args[index:index + len(flags)] == flags)
            _require(not any(flag.startswith("-fno-sanitize=") for flag in args[index + len(flags):]))
            del args[index:index + len(flags)]
        result[(row["origin"], row["path"], _build_path(row["directory"], build_dir),
                _build_path(row["output_path"], build_dir),
                tuple(_build_path(arg, build_dir) for arg in args))] += 1
    return result


def _group(group, kind, plan, options, baseline, targets, baseline_contexts):
    from nico.assessment_cpp_ctest_sanitizers import ctest_operations

    specs = ctest_operations(kind, plan, options)
    _require(isinstance(group, dict) and set(group) == {"operations", "binary_replay"})
    operations, replay = group["operations"], group["binary_replay"]
    _require(isinstance(operations, list) and len(operations) <= len(specs))
    if not operations:
        _require(replay is None)
        return None, 0

    result = {"kind": kind, "required": list(baseline), "executed": None, "passed": None, "skipped": None,
              "state": "incomplete", "binary_replay": None, "binary_instrumentation_verified": False}
    discovery = None
    test_operation = None
    completed_ctest = False
    duration = 0
    for index, (row, spec) in enumerate(zip(operations, specs)):
        raw = _operation_bytes(row, spec)
        duration += row["duration_ms"]
        stage = spec["id"].removeprefix("ctest-" + kind + "-")
        if stage == "tests":
            test_operation = row
            result["ctest_exit_code"] = row["exit_code"]
            # CTest also exits 8 on a completed target failure. Only parseable JUnit
            # with the entire required population can establish that outcome.
            if row["exit_code"] == 8 and not row["timed_out"] and not row["output_truncated"]:
                result["state"] = "failed"
                continue
        if not _ok(row):
            _require(index == len(operations) - 1 and replay is None)
            result["state"] = "timed_out" if row["timed_out"] else "incomplete" if row["output_truncated"] else "failed"
            break
        if stage == "discovery":
            discovery = raw
            try:
                discovered = _discovery(raw)
            except (ValueError, TypeError, KeyError):
                discovered = None
            if discovered != baseline:
                _require(index == len(operations) - 1 and replay is None)
                break
        elif stage == "database":
            database = _retained_file_bytes(raw, 4 * 1024 * 1024)
            contexts = _database(database, None, "/work/" + kind, sanitizer=kind, nested=True, source_targets=targets)
            _require(_population(contexts, kind) == _population(baseline_contexts))
            result["compilation_database_sha256"] = hashlib.sha256(database).hexdigest()
        elif stage == "junit":
            junit = _retained_file_bytes(raw, 2 * 1024 * 1024)
            counts = _junit(junit, baseline)
            result.update(counts, junit_sha256=hashlib.sha256(junit).hexdigest())
            completed_ctest = (_ok(test_operation) and counts["executed"] == counts["passed"] == baseline
                               and not counts["skipped"])
            if not completed_ctest:
                result["state"] = ("failed" if _completed_sanitizer_test_failure(test_operation, counts, junit)
                                   else "incomplete")

    if replay is not None:
        _require(len(operations) == len(specs) and "junit_sha256" in result and discovery is not None)
        proof = validate_evidence(replay, discovery, {"unit_tests": baseline, "integration_tests": []}, kind)
        duration += _replay_milliseconds(replay)
        result.update(binary_replay=proof, binary_instrumentation_verified=proof["binary_instrumentation_verified"])
        if completed_ctest:
            if proof["binary_instrumentation_verified"] and proof["tests_passed"] and proof["passed_tests"] == baseline:
                result["state"] = "complete"
            elif any(outcome["timed_out"] for outcome in proof["native_outcomes"]):
                result["state"] = "timed_out"
            elif proof["binary_instrumentation_verified"] and proof["executed_tests"] == baseline:
                result["state"] = "failed"
    return result, duration


def validate_ctest_sanitizer_evidence(evidence, plan, project_options, baseline_names, targets, *, baseline_contexts):
    _require(isinstance(baseline_contexts, dict) and isinstance(baseline_contexts.get("contexts"), list)
             and bool(baseline_contexts["contexts"]) and plan == derive_ctest_sanitizer_plan(targets, ctest_sanitizer_scope())
             and isinstance(project_options, dict) and _names(baseline_names))
    _require(isinstance(evidence, dict)
             and set(evidence) == {"schema", "groups", "plan_sha256", "duration_ms"}
             and evidence["schema"] == "nico.cpp-ctest-sanitizer-evidence.v1"
             and evidence["plan_sha256"] == _digest(plan)
             and type(evidence["duration_ms"]) is int and 0 <= evidence["duration_ms"] <= plan["total_seconds"] * 1000 + 2000
             and isinstance(evidence["groups"], dict) and set(evidence["groups"]) == set(_KINDS))
    rows, omitted = [], []
    duration = 0
    for kind in _KINDS:
        try:
            row, elapsed = _group(evidence["groups"][kind], kind, plan, project_options,
                                              baseline_names, targets, baseline_contexts)
        except (KeyError, TypeError, IndexError, AttributeError, ParseError) as error:
            raise ValueError("worker_ctest_sanitizer_evidence_invalid") from error
        if row is None:
            omitted.append(kind)
        else:
            _require(not omitted and (not rows or evidence["groups"]["address"]["binary_replay"] is not None
                                     and evidence["groups"]["address"]["binary_replay"].get("error") != "worker_native_test_interrupted"))
            rows.append(row)
        duration += elapsed
    _require(duration <= evidence["duration_ms"] + 2)
    complete = not omitted and all(row["state"] == "complete" for row in rows)
    return {"schema": "nico.cpp-ctest-sanitizer-summary.v1", "complete": complete,
            "error": None if complete else "worker_ctest_sanitizers_incomplete",
            "sanitizers": rows, "sanitizers_not_executed": omitted}


def retained_ctest_sanitizer_bytes(plan, evidence):
    data = canonical_bytes({"schema": "nico.cpp-ctest-sanitizer-retained.v1", "plan": plan, "evidence": evidence})
    _require(0 < len(data) <= MAX_CPP_ARTIFACT_RAW_BYTES)
    return data


def validate_retained_ctest_sanitizers(raw, targets, project_options, scope, baseline_names, *, baseline_contexts):
    _require(isinstance(raw, bytes) and 0 < len(raw) <= MAX_CPP_ARTIFACT_RAW_BYTES)
    artifact = _json(raw)
    plan = derive_ctest_sanitizer_plan(targets, scope)
    _require(isinstance(artifact, dict) and set(artifact) == {"schema", "plan", "evidence"}
             and artifact["schema"] == "nico.cpp-ctest-sanitizer-retained.v1" and artifact["plan"] == plan)
    evidence = artifact["evidence"]
    summary = validate_ctest_sanitizer_evidence(evidence, plan, project_options, baseline_names, targets,
                                                baseline_contexts=baseline_contexts)
    return {"plan": plan, "summary": summary, "native_evidence_sha256": hashlib.sha256(raw).hexdigest(),
            "duration_ms": evidence["duration_ms"]}
