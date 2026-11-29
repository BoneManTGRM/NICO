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
    del build["runtime_scope"]
    if not _bound_ctest_summary(build, scope, _mapping(row.get("worker_provenance"))):
        return build, [], set()

    lines = []
    verified = set()
    rows = [item for item in scope.get("sanitizers") or [] if isinstance(item, Mapping)]
    for kind, label in (("address", "ASan"), ("undefined", "UBSan")):
        matches = [item for item in rows if item.get("kind") == kind]
        if len(matches) != 1:
            if not matches and kind in (scope.get("sanitizers_not_executed") or []):
                lines.append(f"{label} CTest: no se ejecutó." if spanish else f"{label} CTest: did not run.")
            continue
        result = matches[0]
        required, passed = result.get("required"), result.get("passed")
        if isinstance(required, list) and required and isinstance(passed, list):
            tally = f"{len(passed)}/{len(required)}"
            lines.append(f"{label} CTest: {tally} pruebas aprobadas." if spanish else f"{label} CTest: {tally} tests passed.")
        else:
            lines.append(f"{label}: resultados de CTest no disponibles." if spanish else f"{label} CTest results unavailable.")
        proof = _mapping(result.get("binary_replay"))
        if (type(result.get("binary_instrumentation_verified")) is bool
                and proof.get("binary_instrumentation_verified") is result["binary_instrumentation_verified"]
                and replay_outcomes_valid(kind, proof, required)):
            build["native_test_binary_evidence"][kind] = proof
            if proof["binary_instrumentation_verified"]:
                verified.add(kind)
    return build, lines, verified
