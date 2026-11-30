"""Retained evidence contracts for the owned CMake control; no target code executes."""
import base64
import hashlib
import json

import pytest

from nico.assessment_cpp_configure_first_contract import ctest_sanitizer_scope
from nico.assessment_cpp_ctest_sanitizer_evidence import (
    derive_ctest_sanitizer_plan, retained_ctest_sanitizer_bytes, validate_retained_ctest_sanitizers,
)
from nico.assessment_cpp_ctest_sanitizers import ctest_operations, instrumentation_flags
from nico.assessment_cpp_full_project import compilation_contexts
from nico.assessment_worker_receipts import canonical_bytes
from scripts.qualify_cpp_full_project_control import FIXTURE
from tests.test_cpp_native_test_binding import discovery, proof


NAMES = ["integration", "unit"]
UNITS = ["main.cpp", "sum.cpp"]
JUNIT = b'<testsuite tests="2"><testcase name="integration"/><testcase name="unit"/></testsuite>'
TARGETS = {path: hashlib.sha256(content.encode()).hexdigest() for path, content in FIXTURE.items()}


def _wrapped(raw):
    return canonical_bytes({"data": base64.b64encode(raw).decode(), "truncated": False})


def _output(row, raw):
    row.update(output=base64.b64encode(raw).decode(), output_sha256=hashlib.sha256(raw).hexdigest())


def _compile_rows(kind, units=UNITS, flags=None):
    directory = "/work/" + (kind or "build")
    return [{"file": "/work/source/" + path, "directory": directory,
             "arguments": ["/usr/local/bin/g++", "-DVARIANT=1", "-I" + directory + "/include",
                           *(flags if flags is not None else instrumentation_flags(kind) if kind else []),
                           "-g", "-o", f"CMakeFiles/control.dir/{path}.o", "-c", "/work/source/" + path]}
            for path in units]


def _database(kind, units=UNITS, *, flags=None):
    return _wrapped(canonical_bytes(_compile_rows(kind, units, flags)))


def _baseline_contexts():
    return compilation_contexts(canonical_bytes(_compile_rows(None)), TARGETS, "/work/build")


@pytest.fixture
def case():
    plan = derive_ctest_sanitizer_plan(TARGETS, ctest_sanitizer_scope())
    groups = {}
    for kind in ("address", "undefined"):
        outputs = [b"", b"", discovery(group=kind), _database(kind), b"", _wrapped(JUNIT)]
        operations = []
        for spec, raw in zip(ctest_operations(kind, plan, {}), outputs, strict=True):
            row = {"id": spec["id"], "argv": spec["argv"], "user": None, "workdir": None,
                   "environment": spec["environment"], "exit_code": 0, "timed_out": False,
                   "output_truncated": False, "duration_ms": 1}
            _output(row, raw)
            operations.append(row)
        groups[kind] = {"operations": operations, "binary_replay": proof(group=kind)}
    return plan, {"schema": "nico.cpp-ctest-sanitizer-evidence.v1", "groups": groups,
                  "duration_ms": 500, "plan_sha256": hashlib.sha256(canonical_bytes(plan)).hexdigest()}


def _validate(case, *, targets=TARGETS, baseline=NAMES):
    return validate_retained_ctest_sanitizers(retained_ctest_sanitizer_bytes(*case), targets, {},
        ctest_sanitizer_scope(), baseline, baseline_contexts=_baseline_contexts())


def test_both_groups_require_the_full_baseline_population_and_verified_binary_replays(case):
    summary = _validate(case)["summary"]
    assert summary["complete"] and summary["sanitizers_not_executed"] == []
    for row in summary["sanitizers"]:
        assert row["passed"] == row["executed"] == row["required"] == NAMES
        assert row["binary_instrumentation_verified"] is True
        assert row["binary_replay"]["binary_bound_tests"] == row["binary_replay"]["passed_tests"] == NAMES


@pytest.mark.parametrize("fault", ["source", "argv", "digest", "time", "flags", "flags_overridden",
                                  "missing_unit", "missing_junit_test", "unbound_discovery", "unobserved_prefix"])
def test_unbound_or_contradictory_native_operations_are_rejected(case, fault):
    plan, evidence = case
    group = evidence["groups"]["address"]
    rows = group["operations"]
    targets = TARGETS
    if fault == "source":
        targets = {**TARGETS, "sum.cpp": "0" * 64}
    elif fault == "argv":
        rows[4]["argv"].extend(["-R", "^unit$"])
    elif fault == "digest":
        rows[5]["output_sha256"] = "0" * 64
    elif fault == "time":
        evidence["duration_ms"] = 0
    elif fault == "flags":
        _output(rows[3], _database("address", flags=["-O0"]))
    elif fault == "flags_overridden":
        _output(rows[3], _database("address", flags=[*instrumentation_flags("address"), "-fno-sanitize=address"]))
    elif fault == "missing_unit":
        _output(rows[3], _database("address", ["main.cpp"]))
    elif fault == "missing_junit_test":
        _output(rows[5], _wrapped(b'<testsuite tests="1"><testcase name="unit"/></testsuite>'))
    elif fault == "unbound_discovery":
        group["binary_replay"]["discovery_sha256"] = "0" * 64
    else:
        group["operations"] = []
        group["binary_replay"] = None
    with pytest.raises(ValueError):
        _validate((plan, evidence), targets=targets)


@pytest.mark.parametrize("units", [("owned.c",), ("owned.cpp",), ("owned.c", "owned.cpp")],
                         ids=["c-only", "cpp-only", "mixed-c-cpp"])
def test_retained_baseline_and_sanitizers_match_each_language_toolchain(case, units):
    # Data-only worker observations. The three source populations have separate
    # digests; neither a compiler nor a scanner is invoked by this test.
    paths = ["CMakeLists.txt", *units]
    targets = {path: hashlib.sha256(("owned:" + path).encode()).hexdigest() for path in paths}
    plan = derive_ctest_sanitizer_plan(targets, ctest_sanitizer_scope())
    evidence = case[1]
    evidence["plan_sha256"] = hashlib.sha256(canonical_bytes(plan)).hexdigest()
    for kind in (None, "address", "undefined"):
        rows = _compile_rows(kind, units)
        for row, path in zip(rows, units, strict=True):
            row["arguments"][0] = "/usr/local/bin/" + ("gcc" if path.endswith(".c") else "g++")
        raw = canonical_bytes(rows)
        if kind is None:
            baseline = compilation_contexts(raw, targets, "/work/build")
        else:
            _output(evidence["groups"][kind]["operations"][3], _wrapped(raw))
    result = validate_retained_ctest_sanitizers(retained_ctest_sanitizer_bytes(plan, evidence), targets, {},
                                               ctest_sanitizer_scope(), NAMES, baseline_contexts=baseline)
    assert result["summary"]["complete"] is True
    for row in result["summary"]["sanitizers"]:
        assert row["executed"] == row["passed"] == row["binary_replay"]["passed_tests"] == NAMES


def test_timeout_retains_unknown_test_outcome_and_unattempted_kind(case):
    _, evidence = case
    group = evidence["groups"]["address"]
    group["operations"] = group["operations"][:5]
    group["operations"][-1].update(timed_out=True, exit_code=124)
    group["binary_replay"] = None
    evidence["groups"]["undefined"] = {"operations": [], "binary_replay": None}
    summary = _validate(case)["summary"]
    assert not summary["complete"]
    assert summary["sanitizers_not_executed"] == ["undefined"]
    row, = summary["sanitizers"]
    assert row["state"] == "timed_out" and row["passed"] is row["executed"] is None
    assert not row["binary_instrumentation_verified"]


def test_missing_junit_never_counts_a_successful_ctest_exit_as_a_pass(case):
    _, evidence = case
    group = evidence["groups"]["undefined"]
    group["operations"].pop()
    group["binary_replay"] = None
    summary = _validate(case)["summary"]
    assert not summary["complete"] and summary["sanitizers"][1]["passed"] is None


def test_discovery_cannot_select_a_subset_of_required_tests(case):
    _, evidence = case
    group = evidence["groups"]["undefined"]
    group["operations"] = group["operations"][:3]
    group["binary_replay"] = None
    subset = json.loads(discovery(group="undefined"))
    subset["tests"].pop()
    _output(group["operations"][2], canonical_bytes(subset))
    summary = _validate(case)["summary"]
    assert not summary["complete"] and summary["sanitizers"][1]["required"] == NAMES


def test_target_failure_remains_failed_when_separate_binary_replay_succeeds(case):
    _, evidence = case
    rows = evidence["groups"]["address"]["operations"]
    rows[4]["exit_code"] = 8
    _output(rows[5], _wrapped(JUNIT.replace(b'<testcase name="unit"/>',
        b'<testcase name="unit"><failure message="Failed"/></testcase>')))
    summary = _validate(case)["summary"]
    assert not summary["complete"] and summary["sanitizers"][0]["state"] == "failed"
    assert summary["sanitizers"][0]["passed"] == ["integration"]
    assert summary["sanitizers"][1]["state"] == "complete"


def test_second_compile_context_of_same_source_is_required_in_every_sanitizer_build(case):
    baseline = _baseline_contexts()
    baseline["contexts"].append(baseline["contexts"][0])
    with pytest.raises(ValueError, match="worker_ctest_sanitizer_evidence_invalid"):
        validate_retained_ctest_sanitizers(retained_ctest_sanitizer_bytes(*case), TARGETS, {},
            ctest_sanitizer_scope(), NAMES, baseline_contexts=baseline)


@pytest.mark.parametrize(("field", "old", "new"), [
    ("compiler", "/usr/local/bin/g++", "/usr/local/bin/gcc"),
    ("target", "CMakeFiles/control.dir/main.cpp.o", "CMakeFiles/unrelated.dir/main.cpp.o"),
    ("configuration", "-DVARIANT=1", "-DVARIANT=2"),
    ("generated_include", "-I/work/address/include", "-I/work/address/other"),
    ("foreign_configuration", "-I/work/address/include", "-I/work/build/include"),
])
def test_same_sources_and_test_totals_cannot_replace_build_context(case, field, old, new):
    rows = _compile_rows("address")
    args = rows[0]["arguments"]
    args[args.index(old)] = new
    op = case[1]["groups"]["address"]["operations"][3]
    _output(op, _wrapped(canonical_bytes(rows)))
    with pytest.raises(ValueError, match="worker_ctest_sanitizer_evidence_invalid"):
        _validate(case)



@pytest.mark.parametrize("unsupported", ["wrapper", "property", "65_tests", "4096_tests"])
def test_ctest_results_survive_unsupported_binary_replay(case, unsupported):
    from nico.assessment_cpp_native_tests import run_bound_tests

    _, evidence = case
    names = NAMES
    kinds = ["address"]
    if unsupported.endswith("_tests"):
        count = int(unsupported.split("_")[0])
        names = [f"owned_{i:04}" for i in range(count)]
        kinds.append("undefined")
    for kind in kinds:
        group = evidence["groups"][kind]
        discovered = json.loads(discovery(group=kind))
        if unsupported == "wrapper":
            discovered["tests"][0]["command"] = ["/usr/bin/cmake", "-E", "true"]
        elif unsupported == "property":
            discovered["tests"][0]["properties"] = [{"name": "RESOURCE_LOCK", "value": ["owned"]}]
        else:
            discovered["tests"] = [{"name": name, "command": [f"/work/{kind}/control", "unit"]} for name in names]
            xml = f'<testsuite tests="{len(names)}">' + "".join(f'<testcase name="{n}"/>' for n in names) + '</testsuite>'
            _output(group["operations"][5], _wrapped(xml.encode()))
        raw = canonical_bytes(discovered)
        _output(group["operations"][2], raw)

        def no_binary_operation(*_args, **_kwargs):
            pytest.fail("Unsupported replay must not launch a native child")

        group["binary_replay"] = run_bound_tests(no_binary_operation, "owned-container", kind, raw,
                                                 {"unit_tests": names, "integration_tests": []})
    summary = _validate(case, baseline=names)["summary"]
    assert not summary["complete"] and not summary["sanitizers_not_executed"]
    for row in summary["sanitizers"]:
        assert row["passed"] == row["executed"] == row["required"] == names
        if row["kind"] in kinds:
            assert row["state"] == "incomplete"
            assert row["binary_replay"]["binary_bound_tests"] == []
            assert not row["binary_instrumentation_verified"]
        else:
            assert row["state"] == "complete" and row["binary_instrumentation_verified"]

    replay = evidence["groups"]["address"]["binary_replay"]
    replay["tests"].append({"name": names[0]})
    with pytest.raises(ValueError, match="worker_native_test_unsupported_execution"):
        _validate(case, baseline=names)
