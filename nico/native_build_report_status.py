"""Describe native build inputs and sanitizer replay in the Comprehensive report."""
import re
from hashlib import sha256
from collections.abc import Mapping

from nico.assessment_cpp_full_project_report import SUPPORTED_PROFILES, enrich_scanner_stage
from nico.full_assessment_complexity_evidence import CPP_SOURCE_SUFFIXES
from nico.node_scanner_applicability_v1 import valid_input_inventory
from nico.scanner_applicability_v1 import _repository_signals, cppcheck_receipt_matches_report


_EMPTY_DATABASE_SHA256 = sha256(b"").hexdigest()

def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _source_present(canonical, commit):
    assessment = _mapping(canonical.get("assessment"))
    summary = _mapping(assessment.get("scanner_applicability_summary"))
    signals = _mapping(summary.get("repository_signals"))
    if "cpp_source" not in signals:
        signals = _repository_signals(canonical)
    if signals.get("cpp_source") is True:
        return True
    # Frozen reports can retain the source inventory on an ordinary scanner.
    for section in (canonical, assessment):
        for key in ("requested_scanner_records", "scanner_execution_records", "not_applicable_scanner_records"):
            for item in section.get(key) or []:
                row = _mapping(item)
                inventory = _mapping(row.get("applicability_evidence"))
                paths = inventory.get("cpp_input_paths")
                if (isinstance(paths, list) and paths and row.get("commit_sha") == commit
                        and valid_input_inventory(inventory, commit)
                        and any(isinstance(path, str) and path.lower().endswith(CPP_SOURCE_SUFFIXES) for path in paths)):
                    return True
    return False


def retained_baseline_is_bound(row):
    provenance = _mapping(row.get("worker_provenance"))
    build = _mapping(row.get("cpp_build_evidence"))
    baseline = _mapping(build.get("baseline_native_evidence"))
    artifact = _mapping(_mapping(provenance.get("native_artifacts")).get("project-baseline-evidence"))
    projection = _mapping(provenance.get("canonical_projection"))
    digest = baseline.get("native_evidence_sha256")
    return (build.get("profile") == "cpp-configure-first-v2" and baseline.get("collection_complete") is True
            and artifact.get("key") == "project-baseline-evidence" and _digest(digest)
            and digest == projection.get("baseline_native_sha256") == artifact.get("sha256"))


def _bound_build(canonical, row, *, allow_baseline_only=False):
    baseline_only = allow_baseline_only and retained_baseline_is_bound(row)
    return (cppcheck_receipt_matches_report(canonical, row, require_scanner_observation=not baseline_only)
            and row["worker_provenance"].get("profile") == row["cpp_build_evidence"]["profile"])


def observed_native_objects(row):
    """Return bound original-source outputs separately from configured entries."""
    build = _mapping(row.get("cpp_build_evidence"))
    objects = _mapping(_mapping(build.get("baseline_native_evidence")).get("object_observations"))
    fields = ("original_units", "gcc_outputs", "gxx_outputs", "observed_contexts", "configured_contexts")
    if (not retained_baseline_is_bound(row)
            or any(type(objects.get(key)) is not int or objects[key] < 0 for key in fields)
            or not all(_digest(objects.get(key)) for key in
                       ("before_sha256", "after_sha256", "database_sha256", "objects_sha256"))
            or objects["database_sha256"] != build.get("compilation_database_sha256")
            or objects["configured_contexts"] != build.get("configured_invocations")):
        return None
    units, gcc, gxx, observed, configured = (objects[key] for key in fields)
    return objects if 0 < units <= gcc + gxx <= observed <= configured else None


def _observed_build(row):
    build = row["cpp_build_evidence"]
    database = build.get("compilation_database_sha256")
    if (_mapping(row.get("cppcheck_source_coverage")).get("repository_build_executed") is not True
            or not _digest(database) or database == _EMPTY_DATABASE_SHA256):
        return False
    if build["profile"] == "cpp-configure-first-v2":
        count = build.get("configured_invocations")
        baseline = _mapping(build.get("baseline_native_evidence"))
        if "object_observations" in baseline and not observed_native_objects(row):
            return False
        return build.get("compiled") is True and type(count) is int and count > 0
    if build.get("build_completed") is not True or build.get("project_build_system_executed") is not True:
        return False
    baseline = [item for item in build.get("stages") or [] if _mapping(item).get("id") == "baseline-build"]
    if baseline:
        return (len(baseline) == 1 and baseline[0].get("attempted") is True
                and baseline[0].get("status") == "completed" and type(baseline[0].get("exit_code")) is int
                and baseline[0]["exit_code"] == 0)
    # A retained compiler projection can survive trimming of the original stage list.
    compiler = _mapping(_mapping(build.get("compiler_evidence")).get("baseline"))
    compiled = _names(compiler.get("compiled_translation_units"))
    configured = _names(build.get("compilation_database_translation_units"))
    return (bool(compiled) and bool(configured) and compiled <= configured
            and compiled == _names(build.get("compiled_translation_units"))
            and _digest(compiler.get("native_evidence_sha256")))


def _failed_full_project_stage(row):
    """Classify only a uniquely bound, explicitly attempted baseline stage."""
    build = row["cpp_build_evidence"]
    if (build["profile"] == "cpp-configure-first-v2" or build.get("build_completed") is not False
            or build.get("project_build_system_executed") is not True
            or _mapping(row.get("cppcheck_source_coverage")).get("repository_build_executed") is not False):
        return None
    stages = {}
    for candidate in build.get("stages") or []:
        item = _mapping(candidate)
        key = item.get("id")
        if key not in ("baseline-configure", "baseline-build"):
            continue
        if key in stages:
            return None
        stages[key] = item
    configure = stages.get("baseline-configure", {})
    compile_stage = stages.get("baseline-build", {})
    if configure.get("attempted") is not True:
        return None
    configure_status = configure.get("status")
    configure_code = configure.get("exit_code")
    if (configure_status in ("failed", "timed_out") and type(configure_code) is int
            and (configure_status != "failed" or configure_code != 0)
            and compile_stage.get("attempted") is False
            and compile_stage.get("status") == "not_attempted" and compile_stage.get("exit_code") is None):
        return "configure", configure_status
    if (configure_status != "completed" or type(configure_code) is not int or configure_code != 0
            or compile_stage.get("attempted") is not True):
        return None
    status, code = compile_stage.get("status"), compile_stage.get("exit_code")
    if status in ("failed", "timed_out") and type(code) is int and (status != "failed" or code != 0):
        return "build", status
    return None


def _failed_build_copy(outcome, spanish):
    phase, state = outcome
    if spanish:
        phase_text = "configuración base" if phase == "configure" else "compilación base"
        state_text = "falló" if state == "failed" else "excedió el tiempo límite"
        return f"La {phase_text} de C/C++ {state_text}. No se verificó que la compilación se completara."
    phase_text = "configuration" if phase == "configure" else "build"
    state_text = "failed" if state == "failed" else "timed out"
    return f"C/C++ baseline {phase_text} {state_text}. Build completion was not verified."


def _names(values):
    if isinstance(values, list) and all(isinstance(name, str) and name.strip() for name in values):
        names = set(values)
        if len(names) == len(values):
            return names
    return None


def _validated_replay(group, proof, stages, sanitizer):
    """Cross-check the retained binary replay projection against its CTest and controller rows."""
    proof = _mapping(proof)
    required = _names(proof.get("required_tests"))
    by_id = {}
    for item in stages:
        key = item.get("id")
        if key in (f"{group}-unit", f"{group}-integration", f"{group}-native-test-evidence"):
            if key in by_id:
                return False
            by_id[key] = item
    populations = [_names(_mapping(by_id.get(f"{group}-{kind}")).get("required_tests")) for kind in ("unit", "integration")]
    if None in populations or required != populations[0] | populations[1]:
        return False
    controller = _mapping(by_id.get(f"{group}-native-test-evidence"))
    instrumented = proof.get("binary_instrumentation_verified")
    if (type(instrumented) is not bool or sanitizer.get("isolated_binary_replay_verified") is not instrumented
            or controller.get("observation_kind") != "controller" or controller.get("attempted") is not True
            or type(controller.get("exit_code")) is not int or controller["exit_code"] != 0
            or controller.get("status") != ("completed" if instrumented else "partial")):
        return False
    count_fields = ("required_tests", "executed_tests", "binary_bound_tests", "passed_tests")
    if any(_names(controller.get(key)) != _names(proof.get(key)) for key in count_fields):
        return False
    return _replay_outcomes_valid(group, proof, proof.get("required_tests"))


def _replay_outcomes_valid(group, proof, expected_names):
    from nico.assessment_cpp_native_tests import runtime_user

    required = _names(expected_names)
    instrumented = proof.get("binary_instrumentation_verified")
    if type(instrumented) is not bool or required != _names(proof.get("required_tests")):
        return False
    snapshots = _mapping(proof.get("snapshot_hashes"))
    if not required or len(required) > 64 or not snapshots or not all(_digest(value) for value in snapshots.values()):
        return False
    outcomes = proof.get("native_outcomes")
    if not isinstance(outcomes, list) or not all(isinstance(item, Mapping) for item in outcomes):
        return False
    if any(type(item.get("exit_code")) is not int or type(item.get("binary_bound")) is not bool
           or type(item.get("timed_out")) is not bool or type(item.get("output_truncated")) is not bool for item in outcomes):
        return False
    executed = _names([item.get("name") for item in outcomes])
    if executed is None or not executed <= required:
        return False
    # validate_evidence assigns a distinct UID to each test in the sorted plan.
    # Partial evidence can retain any subset, so match users by test name.
    users = {name: runtime_user(group, index) for index, name in enumerate(sorted(required))}
    observed_users = [item.get("runtime_user") for item in outcomes]
    if (proof.get("configured_runtime_users") != list(users.values()) or proof.get("runtime_users") != observed_users
            or observed_users != [users[item["name"]] for item in outcomes]):
        return False
    bound = {item["name"] for item in outcomes if item["binary_bound"]}
    passed = {item["name"] for item in outcomes if item["binary_bound"] and item["exit_code"] == 0
              and not item["timed_out"] and not item["output_truncated"]}
    return (executed == _names(proof.get("executed_tests")) and bound == _names(proof.get("binary_bound_tests"))
            and passed == _names(proof.get("passed_tests")) and (not instrumented or bound == required)
            and proof.get("tests_passed") is (instrumented and passed == required))


def _full_project_report_evidence(build):
    stages = [item for item in build.get("stages") or [] if isinstance(item, Mapping)]
    proofs = _mapping(build.get("native_test_binary_evidence"))
    retained = {}
    verified = set()
    for group in ("address", "undefined"):
        proof = _mapping(proofs.get(group))
        sanitizer = _mapping(_mapping(build.get("sanitizers")).get(group))
        if _validated_replay(group, proof, stages, sanitizer):
            retained[group] = proof
            if proof["binary_instrumentation_verified"]:
                verified.add(group)
    # The renderer also prints controller counts. Discard contradictory replay rows
    # from its presentation copy while preserving compiler and original CTest results.
    withheld = {f"{group}-native-test-evidence" for group in ("address", "undefined") if group not in retained}
    report_build = {**build, "stages": [item for item in stages if item.get("id") not in withheld],
                    "native_test_binary_evidence": retained}
    return report_build, [], verified


def _configured_scope_line(row, spanish):
    build = row["cpp_build_evidence"]
    scope = _mapping(build.get("compilation_scope"))
    projection = _mapping(row["worker_provenance"].get("canonical_projection"))
    if (not scope or not _digest(scope.get("database_sha256")) or not _digest(scope.get("compiler_sha256"))
            or scope["database_sha256"] != build.get("compilation_database_sha256")
            or scope["database_sha256"] != projection.get("compilation_database_sha256")
            or scope["compiler_sha256"] != projection.get("compiler_native_sha256")):
        return None
    fields = ("required_contexts", "checked_contexts", "gcc_invocations", "gxx_invocations", "original_units", "generated_units")
    if any(type(scope.get(field)) is not int or scope[field] < 0 for field in fields):
        return None
    required, checked, gcc, gxx, originals, generated = (scope[field] for field in fields)
    if (required != build.get("configured_invocations") or required != gcc + gxx
            or not 0 < originals + generated <= required or checked > required):
        return None
    if spanish:
        return (f"El compilador verificó {checked} de {required} invocaciones de la configuración evaluada. "
                f"Invocaciones configuradas por compilador (gcc: {gcc}, g++: {gxx}). Unidades de traducción originales: {originals}. Generadas: {generated}.")
    return (f"The compiler verified {checked} of {required} invocations in the assessed configuration. "
            f"Configured invocations by driver (gcc: {gcc}, g++: {gxx}). Original translation units: {originals}. Generated: {generated}.")


def describe_native_build(canonical, stage):
    from nico.v2_premium_report_renderer import _is_spanish

    rows = [_mapping(row) for row in canonical.get("scanner_execution_records") or []]
    projects = [row for row in rows if isinstance((profile := _mapping(row.get("cpp_build_evidence")).get("profile")), str)
                and profile in SUPPORTED_PROFILES]
    if not projects and not _source_present(canonical, _mapping(canonical.get("identity")).get("commit_sha")):
        return stage

    spanish = _is_spanish(canonical)
    bound_projects = [row for row in projects if _bound_build(canonical, row, allow_baseline_only=True)]
    if len(bound_projects) != 1 or not _observed_build(bound_projects[0]):
        failed = (
            _failed_full_project_stage(bound_projects[0])
            if len(bound_projects) == 1 and _bound_build(canonical, bound_projects[0])
            else None
        )
        if failed is not None:
            line = _failed_build_copy(failed, spanish)
            return {**stage, "summary": f"{stage['summary']} {line}", "status": "review_required",
                    "unavailable": [*stage["unavailable"], line]}
        summary = ("No se ha verificado si esta evaluación incluye entradas de compilación nativa."
                   if spanish else "Native build input is unverified for this assessment.")
        if projects and not bound_projects:
            reason = ("La evidencia de ejecución del proyecto C/C++ no está vinculada a un comprobante conservado y verificado de esta evaluación."
                      if spanish else "C/C++ project execution evidence is not bound to a verified retained receipt for this assessment.")
            stage = {**stage, "unavailable": [*stage["unavailable"], reason]}
        return {**stage, "summary": f"{stage['summary']} {summary}",
                "status": "review_required" if projects else stage["status"]}

    row = bound_projects[0]
    build = row["cpp_build_evidence"]
    if build["profile"] == "cpp-configure-first-v2":
        from nico.configure_first_report import configure_first_report_evidence
        report_build, lines, verified = configure_first_report_evidence(row, spanish, _replay_outcomes_valid)
        scope_line = _configured_scope_line(row, spanish)
        if scope_line:
            lines.append(scope_line)
        objects = observed_native_objects(row)
        if objects:
            units = objects["original_units"]
            gcc, gxx = objects["gcc_outputs"], objects["gxx_outputs"]
            lines.append(
                (f"Se observaron archivos objeto nuevos para {units} unidades del repositorio "
                 f"durante la compilación base (gcc: {gcc}, g++: {gxx}).")
                if spanish else
                (f"New object files appeared for {units} repository translation units "
                 f"during the baseline build (gcc: {gcc}, g++: {gxx}).")
            )
    else:
        report_build, lines, verified = _full_project_report_evidence(build)
    stage = enrich_scanner_stage({**canonical, "scanner_execution_records": [{**row, "cpp_build_evidence": report_build}]}, stage)
    if lines:
        stage["summary"] = " ".join([stage["summary"], *lines])
        stage["evidence"].extend(lines)
    gaps = [
        (f"No se ha verificado la repetición aislada de las pruebas con {label}."
         if spanish else f"The isolated {label} test replay is unverified.")
        for group, label in (("address", "ASan"), ("undefined", "UBSan")) if group not in verified
    ]
    if not gaps:
        return stage
    summary = ("Se observó una compilación nativa. La evidencia de la repetición independiente con sanitizadores está incompleta."
               if spanish else "Native build observed. Independent sanitizer replay evidence is incomplete.")
    return {**stage, "summary": f"{stage['summary']} {summary}", "unavailable": [*stage["unavailable"], *gaps]}
