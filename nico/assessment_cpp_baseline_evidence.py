"""Retained, source-bound baseline CTest evidence for ordinary worker results."""
from __future__ import annotations

import base64
import hashlib
import re
from collections import Counter
from xml.etree.ElementTree import ParseError

from nico.assessment_worker_receipts import canonical_bytes
from nico.assessment_cpp_configure_first_contract import RUNTIME_SCHEMAS, SCHEMA_V4
from nico.assessment_cpp_collection import validate_baseline_collection, _operations
from nico.assessment_cpp_collection_transport import validate_transport
from nico.assessment_cpp_full_project_execution import boundary_valid
from nico.assessment_worker_jobs import MAX_CPP_ARTIFACT_RAW_BYTES
from nico.assessment_cpp_full_project import _json

MAX_BASELINE_BYTES = MAX_CPP_ARTIFACT_RAW_BYTES
_ORDER = (
    "image", "create", "start", "analyst-setup", "boundary-before", "scratch-capacity",
    "source-transfer", "boundary-after", "cmake-version", "gcc-version", "g++-version",
    "configure", "configuration-cache", "compilation-database", "unit-test-data",
    "objects-before", "baseline-build", "post-build-database", "objects-after",
    "baseline-test-discovery", "baseline-tests", "baseline-test-log", "baseline-junit",
)
_OPERATIONS = frozenset(_ORDER)
_OBJECTS = {"objects-before", "objects-after"}
_FIELDS = (
    "baseline_execution", "baseline_execution_frozen", "compilation_database",
    "compilation_database_sha256", "native_test_discovery", "tests_discovered",
    "tests_result", "unit_test_data", "boundary", "image_config_digest",
    "project_options", "configuration_cache", "configuration_cache_sha256", "effective_project_options",
)


def _require(condition):
    if not condition:
        raise ValueError("worker_baseline_evidence_invalid")


def _order(rows, probe, configuration):
    # Older retained CTest baselines omitted both observations.
    keys = {row["id"] for row in rows}
    if keys & _OBJECTS:
        _require(configuration.get("schema") == SCHEMA_V4)
    include_objects = bool(keys & _OBJECTS) or "worker_release" in configuration
    return [key for key in _ORDER
            if (key not in _OBJECTS or include_objects)
            and (key != "unit-test-data" or probe.get("unit_test_data") is not None)]


def retained_baseline_bytes(probe, targets, configuration, image, *, runtime_plan=None):
    """Keep native bytes; incomplete probes without captured JUnit remain incomplete."""
    rows = probe.get("operations") or []
    expected = _order(rows, probe, configuration)
    selected = [row for row in rows if row.get("id") in _OPERATIONS]
    if ([row["id"] for row in selected] != expected
            or not isinstance((probe.get("tests_result") or {}).get("junit"), str)):
        return None
    value = {
        "schema": "nico.cpp-baseline-evidence.v1",
        "source_population_sha256": hashlib.sha256(canonical_bytes(targets)).hexdigest(),
        "configuration_sha256": hashlib.sha256(canonical_bytes(configuration)).hexdigest(),
        "image_config_digest": image,
        "runtime_plan": runtime_plan,
        "probe": {**{key: probe.get(key) for key in _FIELDS}, "operations": selected},
    }
    raw = canonical_bytes(value)
    _require(0 < len(raw) <= MAX_BASELINE_BYTES)
    return raw


def _object_observations(operations, database, targets):
    """Only credit a new relocatable at a single, unambiguous configured output."""
    from nico.assessment_cpp_full_project import compilation_contexts

    contexts = compilation_contexts(database, targets, "/work/build")
    rows = contexts["contexts"]
    counts = Counter(row["output_path"] for row in rows)

    def read(key):
        op = operations[key]
        _require(op["duration_ms"] <= 35000 and not op.get("output_artifact"))
        raw = base64.b64decode(op["output"], validate=True)
        _require(0 < len(raw) <= 4 * 1024 * 1024)
        payload = _json(raw)
        _require(isinstance(payload, dict) and set(payload) == {"plan_sha256", "phase", "results"}
                 and payload["plan_sha256"] == op["invocation"][-2]
                 and payload["phase"] == op["invocation"][-1])
        values = payload["results"]
        _require(isinstance(values, list) and len(values) == len(rows))
        return values

    before, after = read("objects-before"), read("objects-after")
    objects = []
    units = set()
    drivers = Counter()
    total = 0
    for row, prior, current in zip(rows, before, after):
        _require(prior in ("absent", "present", "unverified"))
        if current in ("absent", "unverified"):
            continue
        _require(isinstance(current, dict) and set(current) == {"bytes", "sha256"}
                 and type(current["bytes"]) is int and 64 <= current["bytes"] <= 64 * 1024 * 1024
                 and isinstance(current["sha256"], str) and re.fullmatch("[0-9a-f]{64}", current["sha256"]))
        total += current["bytes"]
        _require(total <= 512 * 1024 * 1024)
        if prior == "absent" and counts[row["output_path"]] == 1:
            objects.append({"context_id": row["context_id"], **current})
            if row["origin"] == "original" and row["path"].lower().endswith((".c", ".cc", ".cpp", ".cxx")):
                units.add(row["path"])
                drivers[row["arguments"][0]] += 1
    return {
        "database_sha256": contexts["database_sha256"], "configured_contexts": len(rows),
        "before_sha256": operations["objects-before"]["output_sha256"],
        "after_sha256": operations["objects-after"]["output_sha256"],
        # The two retained operations and frozen database hold the complete
        # per-context evidence. Keep the scanner projection bounded.
        "objects_sha256": hashlib.sha256(canonical_bytes(objects)).hexdigest(),
        "observed_contexts": len(objects), "original_units": len(units),
        "gcc_outputs": drivers["/usr/local/bin/gcc"], "gxx_outputs": drivers["/usr/local/bin/g++"],
        "original_paths_sample": [path for path in sorted(units)[:8] if len(path) <= 160],
    }


def validate_retained_baseline(raw, targets, configuration, image, native):
    """Reconstruct populations from native discovery/JUnit before accepting summaries."""
    _require(isinstance(raw, bytes) and 0 < len(raw) <= MAX_BASELINE_BYTES)
    try:
        value = _json(raw)
        _require(isinstance(value, dict) and set(value) == {
            "schema", "source_population_sha256", "configuration_sha256",
            "image_config_digest", "runtime_plan", "probe",
        })
        _require(value["schema"] == "nico.cpp-baseline-evidence.v1"
                 and value["source_population_sha256"] == hashlib.sha256(canonical_bytes(targets)).hexdigest()
                 and value["configuration_sha256"] == hashlib.sha256(canonical_bytes(configuration)).hexdigest()
                 and value["image_config_digest"] == image)
        probe = value["probe"]
        _require(isinstance(probe, dict) and set(probe) == set(_FIELDS) | {"operations"}
                 and probe["image_config_digest"] == image)
        database = base64.b64decode(probe["compilation_database"], validate=True)
        digest = hashlib.sha256(database).hexdigest()
        _require(0 < len(database) <= 4 * 1024 * 1024
                 and digest == probe["compilation_database_sha256"] == native["compilation_database_sha256"]
                 and probe["baseline_execution_frozen"] == native["baseline_execution_frozen"])
        rows = probe["operations"]
        _require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows))
        expected_order = _order(rows, probe, configuration)
        _require(isinstance(rows, list) and [row["id"] for row in rows] == expected_order
                 and probe["project_options"] == native["project_options"]
                 and boundary_valid(probe["boundary"], profile=configuration["baseline_execution"]["profile"]))
        runtime_plan = value["runtime_plan"]
        if configuration.get("schema") in RUNTIME_SCHEMAS:
            _require(isinstance(runtime_plan, dict)
                     and runtime_plan.get("total_seconds") == configuration["runtime_scope"]["total_seconds"]
                     and hashlib.sha256(canonical_bytes(runtime_plan)).hexdigest() == native["runtime_plan_sha256"])
        else:
            _require(runtime_plan is None)
        def no_external_output(_):
            raise ValueError("worker_baseline_evidence_invalid")
        validate_transport(probe, _operations(rows, no_external_output, allow_baseline_failure=True),
                           targets, runtime_plan=runtime_plan, baseline_only=True)
        baseline = configuration["baseline_execution"]
        if baseline["schema"] == "nico.cpp-baseline-execution.v1":
            _require(digest == baseline["compilation_database_sha256"])
        else:
            _require(probe["baseline_execution_frozen"] == {
                "schema": "nico.cpp-baseline-execution-freeze.v1",
                "source_population_sha256": value["source_population_sha256"],
                "project_options": native["project_options"],
                "compilation_database_sha256": digest,
                "configured_invocations": native["configured_invocations"],
                "freeze_point": "after_configuration_before_build",
            })
        result = validate_baseline_collection(
            probe, baseline, no_external_output, allow_target_failure=True)
        for field, names in (("discovered", result["required"]), ("executed", result["executed"]),
                             ("passed", result["passed"]), ("skipped", result["skipped"])):
            _require(native["tests_" + field + "_count"] == len(names)
                     and native["tests_" + field + "_sha256"] == hashlib.sha256(canonical_bytes(names)).hexdigest())
        passed = result["passed"] == result["required"]
        _require(native["compiled"] is True and native["tests_executed"] is True
                 and native["tests_passed"] is passed)
        operations = {row["id"]: row for row in probe["operations"]}
        if "objects-after" in operations:
            result["object_observations"] = _object_observations(operations, database, targets)
        junit = base64.b64decode(probe["tests_result"]["junit"], validate=True)
        log_payload = _json(base64.b64decode(operations["baseline-test-log"]["output"], validate=True))
        log = base64.b64decode(log_payload["data"], validate=True)
        return {
            **result, "failed": [name for name in result["required"] if name not in result["passed"]],
            "collection_complete": True, "tests_passed": passed,
            "junit_sha256": hashlib.sha256(junit).hexdigest(),
            "ctest_log_sha256": hashlib.sha256(log).hexdigest(),
            "native_exit_code": operations["baseline-tests"]["exit_code"],
            "native_evidence_sha256": hashlib.sha256(raw).hexdigest(),
        }
    except (KeyError, TypeError, IndexError, ParseError) as exc:
        raise ValueError("worker_baseline_evidence_invalid") from exc
