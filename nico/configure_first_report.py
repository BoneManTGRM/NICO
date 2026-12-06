"""Render CTest separately from isolated replay in an observed configure-first build."""
from collections.abc import Mapping
from hashlib import sha256
import re

from nico.assessment_worker_receipts import canonical_bytes


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _bound_ctest_summary(build, scope, provenance):
    artifact = _mapping(_mapping(provenance.get("native_artifacts")).get("project-runtime-evidence"))
    projection = _mapping(provenance.get("canonical_projection"))
    digest = artifact.get("sha256")
    return (isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest)
            and artifact.get("key") == "project-runtime-evidence"
            and projection.get("runtime_native_sha256") == digest
            and type(scope.get("complete")) is bool and build.get("runtime_complete") is scope["complete"]
            and sha256(canonical_bytes(scope)).hexdigest() == build.get("runtime_summary_sha256"))



def _ctest_observations(label, result, spanish, replay_outcomes=()):
    # Only JUnit records establish test outcomes. A later replay can fail even
    # when every original CTest case passed, so use its own process result.
    from nico.native_build_report_status import _names

    required, executed, passed, skipped = (
        _names(result.get(key)) for key in ("required", "executed", "passed", "skipped")
    )
    code, junit = result.get("ctest_exit_code"), result.get("junit_sha256")
    if (not required or executed is None or passed is None or skipped is None
            or executed | skipped != required or executed & skipped or not passed <= executed
            or type(code) is not int or not isinstance(junit, str) or not re.fullmatch("[a-f0-9]{64}", junit)):
        if result.get("state") == "timed_out":
            return ([f"{label}: se agotó el tiempo de ejecución. Los resultados de CTest no están verificados."]
                    if spanish else [f"{label}: execution timed out. CTest results are unverified."])
        return [f"{label}: resultados de CTest no disponibles." if spanish else f"{label} CTest results unavailable."]
    tally = f"{len(passed)}/{len(required)}"
    lines = [f"{label} CTest: {tally} pruebas aprobadas." if spanish else f"{label} CTest: {tally} tests passed."]
    if skipped:
        lines.append(f"{label} CTest: {len(skipped)} pruebas omitidas." if spanish else f"{label} CTest: {len(skipped)} tests skipped.")
    if code == 8 and result.get("state") == "failed" and passed != executed and not skipped:
        lines.append(f"{label} CTest: se registró una falla en las pruebas del proyecto (código 8)." if spanish
                     else f"{label} CTest: a project test failure was recorded (exit 8).")
    elif code != 0:
        lines.append(f"{label} CTest: código de salida {code}." if spanish else f"{label} CTest: exit code {code}.")
    if code == 0 and passed == executed and any(
        item["name"] in passed and item["binary_bound"] and item["exit_code"] != 0
        and not item["timed_out"] and not item["output_truncated"]
        for item in replay_outcomes
    ):
        lines.append(
            f"Al menos una prueba que pasó en CTest con {label} terminó con un código de salida distinto de cero "
            "al ejecutar de nuevo el binario de forma aislada." if spanish else
            f"At least one test that passed in {label} CTest returned a nonzero exit code during its isolated binary replay."
        )
    return lines


def configure_first_report_evidence(row, spanish, replay_outcomes_valid):
    """Return renderer input, CTest-specific observations and independently verified replay kinds."""
    build = {**row["cpp_build_evidence"], "native_test_binary_evidence": {}}
    scope = _mapping(build.get("runtime_scope"))
    if scope.get("schema") != "nico.cpp-ctest-sanitizer-summary.v1":
        # Main's general runtime projection contains CTest, functional and fuzz observations.
        # It has no independent replay of the sanitizer test executables.
        lines = []
        if scope.get("sanitizers"):
            lines.append("Los resultados de las pruebas con sanitizadores provienen de CTest."
                         if spanish else "The sanitizer test results come from CTest.")
        return build, lines, set()

    # This scope contains only CTest and the optional per-test binary replay.
    # The general renderer would manufacture functional-test and fuzz counts for it.
    build["runtime_scope"] = {"schema": scope["schema"]}
    if not _bound_ctest_summary(build, scope, _mapping(row.get("worker_provenance"))):
        return build, [], set()

    lines = []
    verified = set()
    entries = scope.get("sanitizers")
    omitted = scope.get("sanitizers_not_executed")
    if not isinstance(entries, list) or not isinstance(omitted, list):
        return build, [], set()
    rows = [item for item in entries if isinstance(item, Mapping)]
    for kind, label in (("address", "ASan"), ("undefined", "UBSan")):
        matches = [item for item in rows if item.get("kind") == kind]
        if len(matches) != 1:
            if not matches and kind in omitted:
                lines.append(f"{label} CTest: no se ejecutó." if spanish else f"{label} CTest: did not run.")
            continue
        result = matches[0]
        required = result.get("required")
        replay_outcomes = ()
        proof = _mapping(result.get("binary_replay"))
        if (type(result.get("binary_instrumentation_verified")) is bool
                and proof.get("binary_instrumentation_verified") is result["binary_instrumentation_verified"]
                and replay_outcomes_valid(kind, proof, required)):
            build["native_test_binary_evidence"][kind] = proof
            if proof["binary_instrumentation_verified"]:
                verified.add(kind)
                replay_outcomes = proof["native_outcomes"]
        lines.extend(_ctest_observations(label, result, spanish, replay_outcomes))
    return build, lines, verified
