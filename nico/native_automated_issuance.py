"""Require retained, same-run C/C++ evidence before automated report issuance."""
from hashlib import sha256

from nico.assessment_cpp_configure_first_contract import PROFILE
from nico.assessment_cpp_configure_first_projection import BASE_CONFIGURE_FIRST_ARTIFACTS
from nico.assessment_worker_receipts import canonical_bytes
from nico.configure_first_report import _bound_ctest_summary
from nico.native_build_report_status import (
    _bound_build, _digest, _mapping, _names, _observed_build, _replay_outcomes_valid,
)
from nico.self_serve_candidate.source_scope import _confirmed_ordinary, _native_inputs, _native_rows, _snapshot_tree
from nico.snapshot_execution_inputs import verified_inventory_paths
from nico.v2_scanner_reconciliation import explicit_execution_deficit


def _all_tests_passed(result, required):
    return (bool(required) and _names(result.get("required")) == required
            and _names(result.get("executed")) == required and _names(result.get("passed")) == required
            and result.get("failed", []) == [] and result.get("skipped") == [])


def _finding_population_matches(row, projection):
    findings = row.get("findings")
    count = row.get("finding_count")
    digest = projection.get("finding_population_sha256")
    if not isinstance(findings, list) or type(count) is not int or count < 0 or not _digest(digest):
        return False
    if row.get("compact_record") is True:
        # The normal stage stores the count and digest; raw findings stay on the
        # completed worker row. _confirmed_worker_result verifies both there.
        return (row.get("raw_findings_embedded") is False and findings == []
                and (count != 0 or digest == sha256(canonical_bytes([])).hexdigest()))
    return (row.get("canonical_findings_projected") is True and count == len(findings)
            and sha256(canonical_bytes(findings)).hexdigest() == digest)


def _successful_observation(row):
    return (row.get("status") in ("completed", "completed_clean", "completed_with_findings", "completed_no_findings")
            and not explicit_execution_deficit(row)
            and row.get("timed_out") is False and row.get("output_truncated") is False
            and type(row.get("exit_code")) is int and row["exit_code"] == 0
            and all(row.get(key) is True for key in (
                "completed", "verified_for_this_report", "verified_complete",
                "returncode_valid", "output_capture_complete", "raw_artifact_capture_complete")))


def _qualified(row, canonical, identity):
    build = _mapping(row.get("cpp_build_evidence"))
    provenance = _mapping(row.get("worker_provenance"))
    if (not _successful_observation(row) or build.get("profile") != PROFILE
            or not _bound_build(canonical, row) or not _observed_build(row)
            or not all(identity.get(key) for key in ("customer_id", "project_id", "repository"))
            or not _bound_build({"identity": identity}, row)):
        return False
    projection = _mapping(provenance.get("canonical_projection"))
    artifacts = _mapping(provenance.get("native_artifacts"))
    # Reconstruction only emits these fields after checking that the compiler
    # completed every requested context against the source and compilation DB.
    if not _finding_population_matches(row, projection):
        return False
    coverage = _mapping(row.get("cppcheck_source_coverage"))
    contexts = coverage.get("required_context_count")
    compiler = _mapping(build.get("compilation_scope"))
    if (type(compiler.get("required_contexts")) is not int or type(compiler.get("checked_contexts")) is not int
            or compiler["required_contexts"] != compiler["checked_contexts"]
            or compiler["checked_contexts"] != build.get("configured_invocations")
            or compiler["checked_contexts"] != contexts
            or not _digest(compiler.get("compiler_sha256"))
            or compiler["compiler_sha256"] != projection.get("compiler_native_sha256")
            or not _digest(compiler.get("database_sha256"))
            or compiler["database_sha256"] != projection.get("compilation_database_sha256")
            or coverage.get("all_repository_configurations_analyzed") is not True
            or type(contexts) is not int or contexts <= 0 or type(coverage.get("analyzed_context_count")) is not int
            or coverage["analyzed_context_count"] != contexts
            or not _digest(coverage.get("population_sha256"))
            or not _digest(coverage.get("required_contexts_sha256"))
            or coverage["required_contexts_sha256"] != coverage.get("analyzed_contexts_sha256")):
        return False
    if (not BASE_CONFIGURE_FIRST_ARTIFACTS <= artifacts.keys()
            or _mapping(artifacts["project-compilation-database"]).get("sha256") != projection.get("compilation_database_sha256")):
        return False
    for kind in ("compiler", "static", "baseline", "runtime"):
        key = f"project-{kind}-evidence"
        ref = _mapping(artifacts.get(key))
        digest = projection.get(f"{kind}_native_sha256")
        if (not _digest(digest) or ref.get("key") != key or ref.get("sha256") != digest
                or ref.get("storage_backend") != "postgres"
                or not isinstance(ref.get("artifact_id"), str) or not ref["artifact_id"].startswith("scanartifact_")):
            return False

    baseline = _mapping(build.get("baseline_native_evidence"))
    required = _names(baseline.get("required"))
    scope = _mapping(build.get("runtime_scope"))
    counts = [build.get(key) for key in ("tests_discovered_count", "tests_executed_count", "tests_passed_count")]
    if (not required or any(type(count) is not int or count != len(required) for count in counts)
            or type(build.get("tests_skipped_count")) is not int or build["tests_skipped_count"] != 0
            or not _all_tests_passed(baseline, required) or baseline.get("tests_passed") is not True
            or baseline.get("failed") != [] or baseline.get("collection_complete") is not True
            or type(baseline.get("native_exit_code")) is not int or baseline["native_exit_code"] != 0
            or not _digest(baseline.get("junit_sha256")) or not _digest(baseline.get("ctest_log_sha256"))
            or baseline.get("native_evidence_sha256") != projection["baseline_native_sha256"]
            or build.get("tests_executed") is not True or build.get("tests_passed") is not True
            or build.get("compilation_database_sha256") != projection.get("compilation_database_sha256")
            or scope.get("schema") != "nico.cpp-ctest-sanitizer-summary.v1"
            or scope.get("complete") is not True or scope.get("error") is not None
            or scope.get("sanitizers_not_executed") != [] or not _bound_ctest_summary(build, scope, provenance)):
        return False
    results = scope.get("sanitizers")
    if not isinstance(results, list) or len(results) != 2:
        return False
    kinds = set()
    for item in results:
        result = _mapping(item)
        kind = result.get("kind")
        replay = _mapping(result.get("binary_replay"))
        if (kind not in ("address", "undefined") or kind in kinds or not _all_tests_passed(result, required)
                or result.get("state") != "complete" or type(result.get("ctest_exit_code")) is not int
                or result["ctest_exit_code"] != 0 or not _digest(result.get("junit_sha256"))
                or not _digest(result.get("compilation_database_sha256"))
                or result.get("binary_instrumentation_verified") is not True or replay.get("tests_passed") is not True
                or replay.get("binary_instrumentation_verified") is not True
                or not _replay_outcomes_valid(kind, replay, baseline["required"])):
            return False
        kinds.add(kind)
    return True


def _retained_bytes_verified(original, identity, contract):
    from nico.assessment_worker_jobs import CPP_ARTIFACT_KEYS, MAX_CPP_ARTIFACT_GZIP_BYTES, MAX_CPP_ARTIFACT_RAW_BYTES
    from nico.scanner_raw_artifact_storage_v1 import read_scanner_artifact

    binding = dict(run_id=identity.run_id, scan_id=identity.scan_id, customer_id=identity.customer_id,
                   project_id=identity.project_id, repository=identity.repository_id, commit_sha=identity.revision,
                   scanner_name="cppcheck")
    if _mapping(original.get("raw_artifact")).get("storage_backend") != "postgres":
        return False
    receipt = read_scanner_artifact(original, binding=binding, limit=MAX_CPP_ARTIFACT_RAW_BYTES).metadata
    if receipt["availability"] != "verified" or receipt["actual_raw_bytes"] > contract["max_receipt_bytes"]:
        return False
    for key, reference in original["worker_provenance"]["native_artifacts"].items():
        if (key not in CPP_ARTIFACT_KEYS or not isinstance(reference, dict)
                or reference.get("storage_backend") != "postgres" or type(reference.get("gzip_bytes")) is not int
                or not 0 < reference["gzip_bytes"] <= MAX_CPP_ARTIFACT_GZIP_BYTES
                or type(reference.get("retained_bytes")) is not int
                or not 0 < reference["retained_bytes"] <= MAX_CPP_ARTIFACT_RAW_BYTES):
            return False
        child_binding = dict(binding, scanner_name="cppcheck:" + key)
        metadata = read_scanner_artifact(
            {"raw_artifact": reference}, binding=child_binding, limit=MAX_CPP_ARTIFACT_RAW_BYTES,
        ).metadata
        if metadata["availability"] != "verified":
            return False
    return True


def _confirmed_parent_scope(stage, parent, child, job, identity):
    from nico.assessment_cpp_integration import _identity as verified_child_identity
    from nico.comprehensive_client_readiness_v59 import _tool
    from nico.snapshot_scanner_worker import _requested_tool_names

    # The native worker is commissioned for Cppcheck only. The assessment stage
    # points to the ordinary scanner parent, which the dispatcher links to that job.
    if (not parent or parent.get("scan_id") != stage["scan_id"]
            or parent.get("status") != "complete" or parent.get("snapshot_match") is not True
            or parent.get("actual_commit_sha") != identity.revision
            or any(parent.get(key) for key in ("failed_tools", "timed_out_tools", "unavailable_tools", "skipped_tools"))
            or verified_child_identity(parent, child, job) != identity):
        return False
    expected = sorted(_requested_tool_names({}))
    if (sorted(parent["tools_requested"]) != expected
            or sorted(_tool(row) for row in parent["scanner_results"]) != expected):
        return False
    sources = {name: parent["scan_id"] for name in expected}
    sources["cppcheck"] = identity.scan_id
    scanner = stage.get("scanner", {})
    records = stage["scanner_execution_records"]
    return (scanner.get("scan_id", parent["scan_id"]) == parent["scan_id"]
            and ("tools_requested" not in scanner or sorted(scanner["tools_requested"]) == sorted(sources))
            and sorted(_tool(record) for record in records) == sorted(sources)
            and all(record["scan_id"] == sources[_tool(record)] for record in records))


def _confirmed_worker_result(row, tree, stage):
    """Read the exact completed job and server-published scanner result. Never dispatch."""
    from nico.assessment_cpp_production_selection import requester_source_repository_id
    from nico.assessment_worker_jobs import JobConflict, JobIdentity, WorkerJobs, original_dispatch_matches
    from nico.assessment_worker_receipts import validate_contract
    from nico.self_serve_candidate.native_worker_authority import current_requester_worker_release
    from nico.storage import STORE, PostgresAdapter

    if not isinstance(STORE.adapter, PostgresAdapter):
        return False
    provenance = row["worker_provenance"]
    try:
        identity = JobIdentity(**provenance["identity"])
        if provenance.get("job_id") != identity.job_id:
            return False
        job = WorkerJobs(STORE.adapter).get(identity)
        if (not job or job.get("status") != "completed" or job.get("receipt_sha256") != row["raw_artifact_sha256"]
                or job.get("native_artifacts") != provenance["native_artifacts"]):
            return False
        # Validate with this release's worker contract parser. A report cannot
        # opt itself into a producer/schema that the installed worker lacks.
        contract = validate_contract(job["contract"])
        requester_id = requester_source_repository_id(provenance["identity"])
        if requester_id is not None:
            acquisition = _mapping(provenance.get("provisioning"))
            if (type(acquisition.get("requester_repository_id")) is not int
                    or acquisition["requester_repository_id"] != requester_id
                    or acquisition.get("requester_source_transport") not in ("repository_id_blobs", "verified_archive")
                    or acquisition.get("commit_sha") != identity.revision or acquisition.get("tree_sha") != tree
                    or acquisition.get("population_sha256") != row["cppcheck_source_coverage"].get("population_sha256")):
                return False
        if (requester_id is not None
                and (not current_requester_worker_release(identity, contract["image_digest"])
                     or not original_dispatch_matches(job, provenance.get("worker_id"))
                     or job.get("worker_id") != provenance.get("worker_id")
                     or type(job.get("attempts")) is not int or job["attempts"] != 1)):
            return False
        if (sha256(canonical_bytes(contract)).hexdigest() != identity.contract_sha256
                or provenance.get("contract_sha256") != identity.contract_sha256
                or provenance.get("release_revision") != identity.release_revision
                or provenance.get("image_digest") != contract["image_digest"]
                or provenance.get("configuration_sha256") != sha256(canonical_bytes(contract["configuration"])).hexdigest()
                or row.get("scanner_tool_version") != contract["tool_version"]
                or contract["configuration"].get("expected_tree_sha") != tree
                or contract["profile"] != PROFILE
                or _mapping(contract["configuration"].get("runtime_scope")).get("schema")
                != "nico.cpp-ctest-sanitizer-scope.v1"):
            return False
        scan = STORE.adapter.get("scanner_runs", identity.scan_id)
        if (not scan or scan.get("worker_job_id") != identity.job_id
                or scan.get("status") != "complete" or scan.get("snapshot_match") is not True
                or scan.get("receipt_sha256") != job["receipt_sha256"] or scan.get("actual_commit_sha") != identity.revision):
            return False
        if not stage.get("scan_id") or scan.get("parent_scan_id") != stage["scan_id"]:
            return False
        parent = STORE.adapter.get("scanner_runs", stage["scan_id"])
        if not _confirmed_parent_scope(stage, parent, scan, job, identity):
            return False
        original = _native_rows(scan, "scanner_results")
        if len(original) != 1:
            return False
        # publish_receipt writes this row in the transaction that completes the
        # job, after recomputing compiler, CTest and replay data from stored artifacts.
        return (all(original[0].get(key) == row.get(key) for key in (
            "scan_id", "run_id", "commit_sha", "raw_artifact_sha256", "worker_provenance",
            "cppcheck_source_coverage", "cpp_build_evidence", "scanner_tool_version",
            "finding_count"))
            and _successful_observation(original[0])
            and original[0].get("compact_record") is not True
            and _finding_population_matches(original[0], provenance["canonical_projection"])
            and original[0].get("raw_artifact_retention_complete") is True
            and _retained_bytes_verified(original[0], identity, contract))
    except (JobConflict, KeyError, TypeError, ValueError):
        return False


def _bound_scope_allows_issuance(record, canonical):
    stages = record["stage_results"]
    identity = record["identity"]
    commit = identity["commit_sha"]
    tree = _snapshot_tree(stages, commit)
    if not _native_inputs(stages, canonical, commit):
        return _confirmed_ordinary(stages, commit, tree)
    repository = _mapping(_mapping(stages.get("repository_and_delivery_evidence")).get("repository_evidence"))
    paths = verified_inventory_paths(repository.get("execution_input_manifest"), commit, tree)
    if paths is None or "CMakeLists.txt" not in paths:
        return False
    stage = _mapping(stages.get("dependency_security_static_analysis"))
    retained = _native_rows(stage)
    reported = _native_rows(canonical)
    if len(retained) != 1 or len(reported) != 1:
        return False
    # Presentation-only fields can differ across editions; qualification inputs cannot.
    fields = ("run_id", "commit_sha", "scan_id", "repository", "customer_id", "project_id",
              "completed", "verified_for_this_report", "verified_complete", "current_run", "exact_commit_match",
              "execution_observed_for_this_report", "raw_artifact_retention_complete", "raw_artifact_sha256",
              "cpp_build_evidence", "cppcheck_source_coverage", "worker_provenance",
              "scanner_tool_version", "findings", "finding_count", "canonical_findings_projected")
    return (_successful_observation(retained[0])
            and all(retained[0].get(field) == reported[0].get(field) for field in fields)
            and _qualified(reported[0], canonical, identity) and _confirmed_worker_result(reported[0], tree, stage))


def native_evidence_allows_issuance(record, canonical):
    # Retained runs can predate these schemas. Invalid nested types or missing
    # identities withhold the pair without interrupting ordinary worker progress.
    try:
        return _bound_scope_allows_issuance(record, canonical)
    except (KeyError, TypeError, AttributeError, ValueError):
        return False
