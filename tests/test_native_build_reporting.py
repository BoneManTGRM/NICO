"""Human report boundaries for NICO's owned C/C++ source and native test controls."""
import hashlib
from pathlib import Path

import pytest

from nico import v2_premium_report_renderer as renderer
from nico.comprehensive_human_review_package_cleanup_v1 import build_scanner_execution_stage
from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
from nico.full_assessment_complexity_evidence import collect_complexity_evidence
from nico.scanner_applicability_v1 import normalize_scanner_applicability_canonical


PLACEMENT = "docs/evidence/pr1641-placement-ast-20260924/placement.cpp"
# Source-bound positive control, run 46045042396, cpp-full-project-integration/receipt.json.
REVISION = "5d82e8b2dc126bd364d78370285a0fdc85c5a373"
RECEIPT = "62a3be0a36fe96b9d2d768cc6cb84f90cb504697bf1b7b856b18c6122cce043f"
IDENTITY = {
    "repository": "owned/in-memory-control", "commit_sha": REVISION,
    "run_id": "owned-control-9a03fcaedeb145ebb9cf70adeeaa83b1",
    "scan_id": "scan_worker_ff671a1fb69520e23a5cc269bdb965cf1ef1a67c",
    "customer_id": "owned-ci-control", "project_id": "cppcheck-smoke",
}
UNITS = ["main.cpp", "src/library/helper.c", "src/library/sum.cpp"]


def _native_report_row(*, negative=False):
    # A reduced projection of the real retained receipt. Omit the original isolated
    # replay section to model reports whose available evidence ends at CTest.
    identity = dict(IDENTITY)
    receipt = RECEIPT
    if negative:
        identity.update(run_id="owned-control-9459751894ce4b5a8e35f807d2b84eb3",
                        scan_id="scan_worker_f071c9bb60c435c5ad3aadd553171c7145b8570c")
        receipt = "e95411205fe8ee6d9cc73a86e6f2bde976073be4f1cbdfe5f1afb80b967a6d0a"
    profile = "cpp-full-project-v1"
    tests = [
        {"id": f"{group}-{name}", "status": "completed", "exit_code": 0,
         "required_tests": [name], "executed_tests": [name], "passed_tests": [name]}
        for group in ("baseline", "address", "undefined") for name in ("unit", "integration")
    ]
    if negative:
        for case in tests:
            if case["id"].endswith("-unit"):
                case.update(status="failed", exit_code=8, required_tests=["negative"],
                            executed_tests=["negative"], passed_tests=[])
    provenance_identity = {
        "repository_id": identity["repository"], "revision": REVISION,
        **{key: identity[key] for key in ("run_id", "scan_id", "customer_id", "project_id")},
    }
    return {
        **identity, "tool": "cppcheck", "scanner_name": "cppcheck", "status": "completed",
        "snapshot_commit_sha": REVISION, "completed": True, "exit_code": 0,
        "current_run": True, "exact_commit_match": True, "execution_observed_for_this_report": True,
        "raw_artifact_retention_complete": True, "raw_artifact_sha256": receipt,
        "worker_provenance": {
            "identity": provenance_identity, "profile": profile, "receipt_sha256": receipt,
        },
        "cppcheck_source_coverage": {
            "observed_target_count": 3, "repository_build_executed": True,
            "header_context_verified": True,
        },
        "cpp_build_evidence": {
            "profile": profile, "build_completed": True, "project_build_system_executed": True,
            "required_translation_units": UNITS, "compiled_translation_units": UNITS,
            "compilation_database_translation_units": UNITS,
            "compilation_database_sha256": "28c8e6a627c4eac2ece015e25c57895f783ca4a2363a82fec37a73e813c7146a",
            "compiler_evidence": {"baseline": {
                "complete": True, "required_translation_units": UNITS, "compiled_translation_units": UNITS,
                "header_inclusions": {"sum.hpp": UNITS},
                "native_evidence_sha256": "688d1875a77f3c4363e78cb0ddbe6714b2b0ef9c3bfc89dcefd8615f6ed3e559",
            }},
            "sanitizers": {
                group: {"executed": True, "passed": not negative, "instrumentation_configuration_verified": True,
                        "instrumentation_verified": False}
                for group in ("address", "undefined")
            },
            "stages": [{"id": "baseline-build", "attempted": True, "exit_code": 0, "status": "completed"}, *tests],
        },
    }


def _scanner_chapter(language, paths, rows, identity):
    canonical = normalize_scanner_applicability_canonical({
        "identity": identity, "report_language": language,
        "repository_evidence": {"inventory_paths": paths}, "scanner_execution_records": rows,
    })
    return build_scanner_execution_stage(canonical, renderer)


@pytest.mark.parametrize(("language", "unverified"), [
    ("en", "Native build input is unverified for this assessment."),
    ("es-MX", "No se ha verificado si esta evaluación incluye entradas de compilación nativa."),
])
def test_archived_source_alone_does_not_establish_native_build_input(language, unverified):
    source = (Path(__file__).resolve().parents[1] / PLACEMENT).read_bytes()
    assert len(source) == 222
    assert hashlib.sha256(source).hexdigest() == "7d25b10338ffbdf0058e633c8f1d70ba92af3884b00214507b94eee769f8ba4d"
    measured = collect_complexity_evidence({PLACEMENT: source.decode()})
    assert measured["analyzed_source_paths"] == [PLACEMENT]
    assert measured["cpp_build_verified"] is False
    stage = _scanner_chapter(
        language, measured["analyzed_source_paths"], [{"tool": "cppcheck", "state": "unavailable"}],
        {"repository": "BoneManTGRM/NICO", "commit_sha": "1869691b75d0793365bc49fc205cc3b93f27fbff"},
    )
    assert unverified in stage["summary"]


@pytest.mark.parametrize(("language", "observed", "compiler", "ctest", "unverified"), [
    ("en", "Native build observed. Independent sanitizer replay evidence is incomplete.",
     "3/3 units", "passed=1/1", "The isolated {} test replay is unverified."),
    ("es-MX", "Se observó una compilación nativa. La evidencia de la repetición independiente con sanitizadores está incompleta.",
     "3/3 unidades", "aprobadas=1/1", "No se ha verificado la repetición aislada de las pruebas con {}."),
])
def test_observed_build_and_tests_survive_missing_isolated_sanitizer_replays(
    language, observed, compiler, ctest, unverified,
):
    from nico.assessment_cpp_native_tests import COPY_ES, ORIGINAL_CTEST_LIMIT

    records = compact_scanner_records(
        {"scan_id": IDENTITY["scan_id"], "scanner_results": [_native_report_row()]}, commit_sha=REVISION,
    )
    stage = _scanner_chapter(language, UNITS, records, IDENTITY)
    assert observed in stage["summary"]
    assert compiler in stage["summary"] and ctest in stage["summary"]
    absent = ("carece de resultados de repeticiones aisladas" if language == "es-MX"
              else "no isolated replay outcome bound to a verified binary")
    assert any(absent in gap for gap in stage["unavailable"])
    assert (COPY_ES[ORIGINAL_CTEST_LIMIT] if language == "es-MX" else ORIGINAL_CTEST_LIMIT) not in stage["unavailable"]
    for sanitizer in ("ASan", "UBSan"):
        assert unverified.format(sanitizer) in stage["unavailable"]


def _add_address_replay(record):
    build = record["cpp_build_evidence"]
    negative = not build["sanitizers"]["address"]["passed"]
    names = ["integration", "negative" if negative else "unit"]
    passed = ["integration"] if negative else names
    users = ["1002:1002", "1003:1003"]
    times = [36, 37] if negative else [37, 38]
    outcomes = [
        {"name": name, "runtime_user": user, "binary_bound": True, "timed_out": False,
         "output_truncated": False, "exit_code": 7 if name == "negative" else 0, "duration_ms": duration}
        for name, user, duration in zip(names, users, times)
    ]
    proof = {
        "required_tests": names, "executed_tests": names, "binary_bound_tests": names, "passed_tests": passed,
        "binary_instrumentation_verified": True, "tests_passed": not negative, "native_outcomes": outcomes,
        "configured_runtime_users": users, "runtime_users": users,
        "snapshot_hashes": {"/work/address/control": "1ad0ae0bbc7782c34d3451e3d66cd78224d9f346e36046a194d3be41836e0ba2"},
        "scope": ("immutable selected native test binary replays in a snapshot working directory; "
                  "not original CTest execution-time identity or coverage of every code path"),
    }
    build["native_test_binary_evidence"] = {"address": proof}
    build["sanitizers"]["address"]["isolated_binary_replay_verified"] = True
    build["stages"].append({
        "id": "address-native-test-evidence", "observation_kind": "controller", "status": "completed",
        "attempted": True, "exit_code": 0, "required_tests": names, "executed_tests": names,
        "binary_bound_tests": names, "passed_tests": passed,
    })
    return proof


def _english_chapter_for_record(record, identity=None):
    records = compact_scanner_records(
        {"scan_id": record["scan_id"], "scanner_results": [record]}, commit_sha=REVISION,
    )
    return _scanner_chapter("en", UNITS, records, identity or {k: record[k] for k in IDENTITY})


def test_verified_failed_asan_replay_is_distinct_from_absent_ubsan_replay():
    record = _native_report_row(negative=True)
    _add_address_replay(record)
    stage = _english_chapter_for_record(record)
    assert "The isolated UBSan test replay is unverified." in stage["unavailable"]
    assert "The isolated ASan test replay is unverified." not in stage["unavailable"]
    assert any("Isolated test / address / negative: native exit=7" in line for line in stage["evidence"])


@pytest.mark.parametrize("inconsistency", ["other_customer", "project_not_executed"])
def test_source_only_status_suppresses_unbound_or_contradictory_build_claims(inconsistency):
    record = _native_report_row()
    identity = dict(IDENTITY)
    if inconsistency == "other_customer":
        identity["customer_id"] = "another-customer"
    else:
        record["cpp_build_evidence"]["project_build_system_executed"] = False
    chapter = _english_chapter_for_record(record, identity)
    assert "Native build input is unverified for this assessment." in chapter["summary"]
    assert "C/C++ project execution: build completed" not in chapter["summary"]
    assert "Direct compiler verification" not in chapter["summary"]
    assert not any("Sanitizer flags are verified" in gap for gap in chapter["unavailable"])


@pytest.mark.parametrize("defect", [
    "snapshot_hashes", "native_outcomes", "test_stage_population", "unnamed_test", "malformed_proofs",
])
def test_incomplete_binary_replay_cannot_suppress_the_sanitizer_gap(defect):
    record = _native_report_row()
    proof = _add_address_replay(record)
    if defect == "test_stage_population":
        stage = record["cpp_build_evidence"]["stages"][-1]
        stage["required_tests"] = ["integration"]
    elif defect == "unnamed_test":
        for key in ("binary_bound_tests", "executed_tests", "required_tests"):
            proof[key] = [None]
    elif defect == "malformed_proofs":
        record["cpp_build_evidence"]["native_test_binary_evidence"] = ["address"]
    else:
        del proof[defect]
    chapter = _english_chapter_for_record(record)
    assert "The isolated ASan test replay is unverified." in chapter["unavailable"]
    assert "Isolated binary replays / address: 2/2 bound" not in chapter["summary"]


def test_observed_baseline_build_and_ctest_without_optional_direct_compiler_evidence():
    record = _native_report_row()
    # The original owned baseline build exited 0. Model the v1 projection that
    # retains this stage and its CTest outcomes without the optional attachment.
    build = record["cpp_build_evidence"]
    build["compiled_translation_units"] = None
    del build["compiler_evidence"]
    record["cppcheck_source_coverage"]["header_context_verified"] = False
    chapter = _english_chapter_for_record(record)
    assert "Native build observed." in chapter["summary"]
    assert "baseline-unit: completed; native exit=0; executed=1/1; passed=1/1" in chapter["summary"]
    assert "Direct compiler verification" not in chapter["summary"]
    assert "The isolated ASan test replay is unverified." in chapter["unavailable"]


def test_retained_compiler_projection_survives_a_trimmed_run_report():
    record = _native_report_row()
    build = record["cpp_build_evidence"]
    build["stages"] = [stage for stage in build["stages"] if stage["id"] != "baseline-build"]
    identity = {key: record[key] for key in ("run_id", "commit_sha")}
    chapter = _english_chapter_for_record(record, identity)
    assert "Native build observed." in chapter["summary"]
    assert "3/3 units" in chapter["summary"] and "passed=1/1" in chapter["summary"]
    assert "The isolated ASan test replay is unverified." in chapter["unavailable"]


@pytest.mark.parametrize("defect", [
    "unattempted_controller", "nonzero_controller", "wrong_controller_kind", "duplicate_controller",
    "missing_users", "wrong_user", "contradictory_instrumentation", "contradictory_pass",
])
def test_contradictory_replay_leaves_compiler_and_ctest_evidence_visible(defect):
    record = _native_report_row()
    proof = _add_address_replay(record)
    build = record["cpp_build_evidence"]
    controller = build["stages"][-1]
    if defect == "unattempted_controller":
        controller.update(attempted=False, status="not_attempted", exit_code=None)
    elif defect == "nonzero_controller":
        controller.update(exit_code=1, status="failed")
    elif defect == "wrong_controller_kind":
        del controller["observation_kind"]
    elif defect == "duplicate_controller":
        build["stages"].append(dict(controller))
    elif defect == "missing_users":
        del proof["configured_runtime_users"], proof["runtime_users"]
    elif defect == "wrong_user":
        proof["native_outcomes"][0]["runtime_user"] = "0:0"
        proof["runtime_users"][0] = "0:0"
    elif defect == "contradictory_instrumentation":
        build["sanitizers"]["address"]["isolated_binary_replay_verified"] = False
    else:
        proof["tests_passed"] = False
    stage = _english_chapter_for_record(record)
    assert "The isolated ASan test replay is unverified." in stage["unavailable"]
    assert "Isolated binary replays / address:" not in stage["summary"]
    assert "3/3 units" in stage["summary"] and "passed=1/1" in stage["summary"]


def test_partially_bound_asan_replay_retains_the_measured_outcome():
    record = _native_report_row()
    proof = _add_address_replay(record)
    build = record["cpp_build_evidence"]
    controller = build["stages"][-1]
    controller["status"] = "partial"
    for key in ("executed_tests", "binary_bound_tests", "passed_tests"):
        proof[key] = controller[key] = ["unit"]
    proof.update(native_outcomes=proof["native_outcomes"][1:], runtime_users=["1003:1003"],
                 binary_instrumentation_verified=False, tests_passed=False)
    build["sanitizers"]["address"]["isolated_binary_replay_verified"] = False
    stage = _english_chapter_for_record(record)
    assert "Isolated binary replays / address: 1/2 bound; 1/2 passed." in stage["summary"]
    assert any("Isolated test / address / unit: native exit=0" in line for line in stage["evidence"])
    assert "The isolated ASan test replay is unverified." in stage["unavailable"]


def test_unrelated_scanner_row_cannot_erase_the_bound_build_evidence():
    record = _native_report_row()
    stale = _native_report_row()
    stale["worker_provenance"]["identity"]["project_id"] = "different-project"
    chapter = build_scanner_execution_stage({
        "identity": IDENTITY, "scanner_execution_records": [stale, record],
    }, renderer)
    assert "Native build observed." in chapter["summary"]
    assert "3/3 units" in chapter["summary"]
    assert chapter["summary"].count("Direct compiler verification") == 1

@pytest.mark.parametrize("failed_replay", [False, True])
def test_configure_first_keeps_ctest_separate_from_bound_and_missing_replays(failed_replay):
    from nico.assessment_cpp_configure_first_projection import project_configure_first_record
    from nico.assessment_worker_receipts import canonical_bytes, validate_receipt
    from tests.test_cpp_configure_first_projection import _failed_runtime_complete_static_fixture
    from tests.test_cpp_native_test_binding import Commands, config, discovery, proof, validate_evidence

    ident, plan, receipt, _, _, reconstruction = _failed_runtime_complete_static_fixture()
    commands = Commands("address")
    if failed_replay:
        commands.fail_test = "unit"
    replay = validate_evidence(proof(commands), discovery(), config(), "address")
    required = ["integration", "unit"]
    sanitizer = {"required": required, "executed": required, "passed": required, "skipped": [],
                 "junit_sha256": "1" * 64, "ctest_exit_code": 0}
    scope = {"schema": "nico.cpp-ctest-sanitizer-summary.v1", "complete": False,
             "sanitizers": [{"kind": "address", **sanitizer, "binary_replay": replay,
                             "binary_instrumentation_verified": True},
                            {"kind": "undefined", **sanitizer, "binary_replay": None,
                             "binary_instrumentation_verified": False}],
             "sanitizers_not_executed": []}
    native_digest = receipt["native"]["artifacts"]["project-runtime-evidence"]["sha256"]
    reconstruction["runtime"] = {"summary": scope, "native_evidence_sha256": native_digest}
    receipt["native"]["runtime_summary_sha256"] = hashlib.sha256(canonical_bytes(scope)).hexdigest()
    receipt["native_sha256"] = hashlib.sha256(canonical_bytes(receipt["native"])).hexdigest()
    encoded, record, _ = validate_receipt(ident, plan, receipt["lease_id"], receipt["worker_id"], receipt)
    record = project_configure_first_record(record, ident, plan, receipt, reconstruction)
    record.update(raw_artifact_retention_complete=True, raw_artifact_sha256=hashlib.sha256(encoded).hexdigest())
    identity = {key: record[key] for key in IDENTITY}
    chapter = _scanner_chapter("en", ["src/a.cpp"], [record], identity)
    assert "ASan CTest: 2/2 tests passed." in chapter["summary"]
    assert "UBSan CTest: 2/2 tests passed." in chapter["summary"]
    assert "Results cover this configuration and its selected CTest cases." in chapter["unavailable"]
    assert not any("LibFuzzer" in gap for gap in chapter["unavailable"])
    spanish = _scanner_chapter("es-MX", ["src/a.cpp"], [record], identity)
    assert "Los resultados se limitan a esta configuración y a las pruebas seleccionadas de CTest." in spanish["unavailable"]
    assert "UBSan CTest: 2/2 pruebas aprobadas." in spanish["summary"]
    assert "Functional runtime tests" not in chapter["summary"]
    assert "Bounded fuzz" not in chapter["summary"]
    assert f"Isolated test / address / unit: native exit={7 if failed_replay else 0}" in " ".join(chapter["evidence"])
    assert "The isolated ASan test replay is unverified." not in chapter["unavailable"]
    assert "The isolated UBSan test replay is unverified." in chapter["unavailable"]


@pytest.mark.parametrize("spanish", [False, True])
def test_sanitizer_ctest_preserves_failures_skips_and_unknown_counts(spanish):
    from nico.configure_first_report import _ctest_observations

    case = {"required": ["library", "api"], "executed": ["library", "api"], "passed": ["api"],
            "skipped": [], "junit_sha256": "a" * 64, "ctest_exit_code": 8, "state": "failed"}
    failed = " ".join(_ctest_observations("UBSan", case, spanish))
    assert "1/2" in failed and ("falla en las pruebas" if spanish else "project test failure") in failed
    skipped = " ".join(_ctest_observations("UBSan", {**case, "executed": ["api"], "skipped": ["library"]}, spanish))
    assert "1/2" in skipped and ("omitidas" if spanish else "skipped") in skipped
    for change in ({"passed": ["library", "library"]}, {"required": ["other"]}, {"junit_sha256": None},
                   {"executed": None}, {"ctest_exit_code": False}):
        withheld = " ".join(_ctest_observations("UBSan", {**case, **change}, spanish))
        assert ("no disponibles" if spanish else "unavailable") in withheld and "1/2" not in withheld
    timeout = " ".join(_ctest_observations("UBSan", {**case, "state": "timed_out", "junit_sha256": None}, spanish))
    assert ("agotó el tiempo" if spanish else "timed out") in timeout
