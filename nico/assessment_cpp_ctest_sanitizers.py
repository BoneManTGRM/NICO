"""Run both sanitizer configurations against the full discovered CTest population."""
import hashlib
import time

from nico.assessment_cpp_full_project import _discovery
from nico.assessment_cpp_full_project_execution import READ_PROGRAM
from nico.assessment_cpp_native_tests import run_bound_tests
from nico.assessment_cpp_runtime_execution import _ok, _output, _run
from nico.assessment_worker_receipts import canonical_bytes


PLAN_SCHEMA = "nico.cpp-ctest-sanitizer-plan.v1"
KINDS = ("address", "undefined")
SANITIZER_ENV = {"ASAN_OPTIONS": "detect_leaks=0:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}


def instrumentation_flags(kind):
    return [f"-fsanitize={kind}", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer", "-fno-pie"]


def ctest_operations(kind, plan, project_options):
    """The fixed argv and output/time budgets also apply during reconstruction."""
    if kind not in KINDS:
        raise ValueError("worker_ctest_sanitizer_kind_invalid")
    directory = "/work/" + kind
    scope = plan["sanitizers"]
    flags = " ".join(instrumentation_flags(kind))
    configure = ["cmake", "-S", "/work/source", "-B", directory, "-G", "Unix Makefiles",
                 "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                 "-DCMAKE_C_COMPILER=/usr/local/bin/gcc", "-DCMAKE_CXX_COMPILER=/usr/local/bin/g++",
                 *["-D" + key + "=" + value for key, value in sorted(project_options.items())],
                 "-DCMAKE_C_FLAGS=" + flags, "-DCMAKE_CXX_FLAGS=" + flags,
                 f"-DCMAKE_EXE_LINKER_FLAGS=-fsanitize={kind} -no-pie"]
    junit = directory + "/nico-ctest-junit.xml"
    read = ["python3", "-I", "-S", "-c", READ_PROGRAM]
    commands = (
        ("configure", configure, 90, 262144),
        ("build", ["cmake", "--build", directory, "--parallel", str(scope["parallel"])],
         scope["build_seconds"], 1024 * 1024),
        ("discovery", ["ctest", "--test-dir", directory, "--show-only=json-v1"], 60, 4 * 1024 * 1024),
        ("database", [*read, directory + "/compile_commands.json", str(4 * 1024 * 1024)], 30, 6 * 1024 * 1024),
        ("tests", ["ctest", "--test-dir", directory, "--parallel", str(scope["parallel"]),
                   "--timeout", str(scope["test_case_seconds"]), "--no-tests=error", "--output-on-failure",
                   "--output-junit", junit], scope["test_seconds"], 1024 * 1024),
        ("junit", [*read, junit, str(2 * 1024 * 1024)], 30, 4 * 1024 * 1024),
    )
    return [{"id": f"ctest-{kind}-{key}", "argv": argv, "seconds": seconds, "limit": limit,
             "environment": dict(SANITIZER_ENV) if key == "tests" else {}}
            for key, argv, seconds, limit in commands]


def execute_ctest_sanitizers(observe, container, plan, project_options, names):
    # probe_project_configuration has bound the entire plan to source and release-owned limits.
    if (plan.get("schema") != PLAN_SCHEMA
            or not isinstance(names, list) or not names or names != sorted(set(names))):
        raise ValueError("worker_ctest_sanitizer_contract_invalid")
    start = time.monotonic()
    deadline = start + plan["total_seconds"]
    evidence = {"schema": "nico.cpp-ctest-sanitizer-evidence.v1",
                "plan_sha256": hashlib.sha256(canonical_bytes(plan)).hexdigest(),
                "groups": {kind: {"operations": [], "binary_replay": None} for kind in KINDS}}

    def bounded(key, argv, *, data=None, limit, seconds):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return observe("runtime-" + key, argv, data=data, limit=limit, seconds=min(seconds, remaining))

    try:
        for kind in KINDS:
            group = evidence["groups"][kind]
            discovery = None
            for spec in ctest_operations(kind, plan, project_options):
                operation = _run(bounded, spec["id"], container, spec["argv"], seconds=spec["seconds"],
                                 limit=spec["limit"], environment=spec["environment"])
                group["operations"].append(operation)
                if (not _ok(operation) and not (spec["id"].endswith("-tests") and operation["exit_code"] == 8
                        and not operation["timed_out"] and not operation["output_truncated"])):
                    break
                if spec["id"].endswith("-discovery"):
                    discovery = _output(operation, spec["limit"])
                    try:
                        matching = _discovery(discovery) == names
                    except (KeyError, TypeError, ValueError):
                        matching = False
                    if not matching:
                        break
            else:
                replay_index = 0

                def replay(argv, *, data=None, max_output, seconds):
                    nonlocal replay_index
                    # Record each raw exit in the nested replay proof. Bound both wall time
                    # and output exactly as for the existing full-project replay controller.
                    opts = ["--env=" + key + "=" + val for key, val in sorted(SANITIZER_ENV.items())]
                    position = argv.index(container)
                    replay_index += 1
                    try:
                        return bounded(f"ctest-{kind}-replay-{replay_index}", [*argv[:position], *opts, *argv[position:]],
                                       data=data, limit=max_output, seconds=seconds)
                    except TimeoutError:
                        # Let the replay controller return the observations completed before the deadline.
                        raise ValueError("worker_native_test_interrupted") from None

                group["binary_replay"] = run_bound_tests(replay, container, kind, discovery,
                                                         {"unit_tests": names, "integration_tests": []})
                if group["binary_replay"]["error"] == "worker_native_test_interrupted":
                    break
                continue
            break
    except TimeoutError:
        # Preserve the observed prefix. An absent command can never certify completion.
        pass
    evidence["duration_ms"] = int((time.monotonic() - start) * 1000)
    return evidence
