"""Generic CTest sanitizer dispatch and native-exit retention, without a runner."""
import pytest

from nico.assessment_cpp_ctest_sanitizers import KINDS, PLAN_SCHEMA, SANITIZER_ENV, execute_ctest_sanitizers
from nico.assessment_cpp_native_tests import validate_evidence
from tests.test_cpp_native_test_binding import Commands, discovery


def plan():
    return {"schema": PLAN_SCHEMA, "total_seconds": 4200, "sanitizers": {
        "kinds": list(KINDS), "build_seconds": 1200, "test_seconds": 900,
        "test_case_seconds": 300, "parallel": 4}}


class Observer:
    def __init__(self, *, test_failure=False, stop="", timed_out=False):
        self.calls = {}
        self.test_failure = test_failure
        self.stop = stop
        self.timed_out = timed_out
        self.replays = {kind: Commands(kind) for kind in KINDS}
        if test_failure:
            self.replays["address"].fail_test = "unit"

    def __call__(self, key, argv, *, data=None, limit, seconds):
        self.calls[key] = argv
        _, _, kind, op = key.split("-", 3)
        if op.startswith("replay-"):
            return self.replays[kind](argv, data=data)
        failed = key == self.stop
        return {"exit_code": 124 if failed else 8 if self.test_failure and kind == "address" and op == "tests" else 0,
                "timed_out": failed and self.timed_out, "output_truncated": False,
                "output": discovery(group=kind) if op == "discovery" else b""}


@pytest.mark.parametrize("test_failure", [False, True])
def test_both_configurations_execute_all_discovered_tests_and_retain_outcomes(test_failure):
    observe = Observer(test_failure=test_failure)
    names = ["integration", "unit"]
    evidence = execute_ctest_sanitizers(observe, "owned-container", plan(), {}, names)
    for kind in KINDS:
        group = evidence["groups"][kind]
        configure = observe.calls[f"runtime-ctest-{kind}-configure"]
        assert any(v.startswith(f"-DCMAKE_C_FLAGS=-fsanitize={kind} ") for v in configure)
        assert any(v.startswith(f"-DCMAKE_CXX_FLAGS=-fsanitize={kind} ") for v in configure)
        tests = observe.calls[f"runtime-ctest-{kind}-tests"]
        assert "-R" not in tests and "-E" not in tests
        assert all("--env=" + key + "=" + value in tests for key, value in SANITIZER_ENV.items())
        test = next(row for row in group["operations"] if row["id"].endswith("-tests"))
        failed = test_failure and kind == "address"
        assert test["exit_code"] == (8 if failed else 0)
        replay = validate_evidence(group["binary_replay"], discovery(group=kind),
                                   {"unit_tests": names, "integration_tests": []}, kind)
        assert replay["binary_bound_tests"] == names
        assert replay["tests_passed"] is (not failed)


def test_missing_discovered_test_stops_before_native_test_execution():
    observe = Observer()
    evidence = execute_ctest_sanitizers(observe, "owned-container", plan(), {}, ["integration", "negative", "unit"])
    assert evidence["groups"]["address"]["operations"][-1]["id"] == "ctest-address-discovery"
    assert evidence["groups"]["address"]["binary_replay"] is None
    assert evidence["groups"]["undefined"]["operations"] == []


def test_timeout_preserves_native_exit_and_stops_before_other_configuration():
    observe = Observer(stop="runtime-ctest-address-tests", timed_out=True)
    evidence = execute_ctest_sanitizers(observe, "owned-container", plan(), {}, ["integration", "unit"])
    terminal = evidence["groups"]["address"]["operations"][-1]
    assert terminal["timed_out"] and terminal["exit_code"] == 124
    assert evidence["groups"]["address"]["binary_replay"] is None
    assert not evidence["groups"]["undefined"]["operations"]


def test_probe_retains_baseline_and_cleans_up_after_sanitizer_configure_failure(tmp_path):
    from nico.assessment_cpp_configuration_probe import probe_project_configuration
    from nico.assessment_cpp_configure_first_contract import ctest_sanitizer_scope
    from nico.assessment_cpp_ctest_sanitizer_evidence import derive_ctest_sanitizer_plan
    from nico.assessment_cpp_native_tests import SETUP_PROGRAM
    from tests.test_cpp_baseline_execution import Native, contract, source

    root, targets = source(tmp_path)
    native = Native(targets)
    runtime_plan = derive_ctest_sanitizer_plan(targets, ctest_sanitizer_scope())

    def configure_failure(argv, **kwargs):
        observed = native(argv, **kwargs)
        if "-B" in argv and "/work/address" in argv:
            observed["exit_code"] = 2
        return observed

    result = probe_project_configuration(root, targets, "sha256:" + "a" * 64, project_options={"BUILD_TESTS": "ON"},
                                         runtime_plan=runtime_plan, baseline_execution=contract(), command=configure_failure)
    assert result["compiled"] and result["tests_passed"] and result["cleanup_verified"]
    assert result["status"] == "UNPROVEN"
    assert result["runtime_summary"]["sanitizers_not_executed"] == ["undefined"]
    assert result["runtime_evidence"]["groups"]["address"]["operations"][0]["exit_code"] == 2
    commands = [argv for argv, _ in native.calls]
    assert next(i for i, argv in enumerate(commands) if SETUP_PROGRAM in argv) < next(
        i for i, argv in enumerate(commands) if "cmake" in argv and "-S" in argv)
    assert commands[-1][1:3] == ["rm", "--force"]
