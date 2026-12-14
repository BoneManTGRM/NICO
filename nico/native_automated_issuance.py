"""Require retained, same-run C/C++ evidence before automated report issuance."""
from hashlib import sha256
from itertools import chain
import re

from nico.assessment_cpp_configure_first_contract import PROFILE
from nico.assessment_cpp_configure_first_projection import BASE_CONFIGURE_FIRST_ARTIFACTS
from nico.assessment_worker_receipts import canonical_bytes
from nico.node_scanner_applicability_v1 import justified_inapplicability
from nico.configure_first_report import _bound_ctest_summary
from nico.full_assessment_complexity_evidence import CPP_SOURCE_SUFFIXES
from nico.native_build_report_status import (
    _bound_build, _digest, _mapping, _names, _observed_build, _replay_outcomes_valid, _source_present,
)
from nico.scanner_applicability_v1 import _repository_signals


def _native_rows(section, key="scanner_execution_records"):
    return [row for row in section.get(key) or [] if isinstance(row, dict)
            and (row.get("scanner_name") or row.get("tool")) == "cppcheck"]


def _snapshot_tree(stages, commit):
    snapshot = _mapping(_mapping(stages.get("immutable_repository_snapshot")).get("snapshot"))
    tree = snapshot.get("tree_sha")
    if (snapshot.get("status") == "attached" and snapshot.get("exact_commit_verified") is True
            and snapshot.get("commit_sha") == commit and re.fullmatch("[a-f0-9]{40}", str(commit))
            and isinstance(tree, str) and re.fullmatch("[a-f0-9]{40}", tree)):
        return tree
    return None


def _confirmed_ordinary(stages, commit, tree):
    if not tree:
        return False
    repository = _mapping(_mapping(stages.get("repository_and_delivery_evidence")).get("repository_evidence"))
    manifest = repository.get("execution_input_manifest")
    if manifest is None:
        # Legacy records may predate the execution manifest. Accept the stored
        # exact-commit, complete scanner inventory only for an explicit exclusion.
        scanners = _mapping(stages.get("dependency_security_static_analysis"))
        rows = _native_rows(scanners) + _native_rows(scanners, "not_applicable_scanner_records")
        return any(row.get("applicable") is False and row.get("commit_sha") == commit
                   and justified_inapplicability(row.get("applicability_evidence"), "cppcheck", commit)
                   for row in rows)
    manifest = _mapping(manifest)
    paths = manifest.get("inventory_paths")
    return (manifest.get("schema") == "nico.snapshot-execution-inputs.v1"
            and manifest.get("inventory_complete") is True and manifest.get("snapshot_identity_verified") is True
            and manifest.get("snapshot_commit_sha") == commit and manifest.get("snapshot_tree_sha") == tree
            and isinstance(paths, list) and all(isinstance(path, str) and path for path in paths)
            and paths == sorted(set(paths)) and "CMakeLists.txt" not in paths
            and manifest.get("manifest_sha256") == sha256(canonical_bytes(
                {key: value for key, value in manifest.items() if key != "manifest_sha256"})).hexdigest())


def _native_inputs(stages, canonical, commit):
    repository = _mapping(_mapping(stages.get("repository_and_delivery_evidence")).get("repository_evidence"))
    manifest = _mapping(repository.get("execution_input_manifest"))
    lists = (manifest.get(key) for key in ("inventory_paths", "selected_paths", "unverified_paths"))
    paths = chain(_mapping(manifest.get("members")), *(items for items in lists if isinstance(items, list)))
    if any(isinstance(path, str) and path.lower().endswith(CPP_SOURCE_SUFFIXES) for path in paths):
        return True
    if _source_present(canonical, commit) or _repository_signals(canonical)["cpp_source"]:
        return True
    scanner = _mapping(stages.get("dependency_security_static_analysis"))
    if canonical.get("cpp_worker_child") or scanner.get("cpp_worker_child") or _source_present(scanner, commit):
        return True
    for section in (scanner, canonical, _mapping(canonical.get("assessment"))):
        for key in ("requested_scanner_records", "scanner_execution_records", "not_applicable_scanner_records"):
            for row in _native_rows(section, key):
                count = _mapping(row.get("cppcheck_source_coverage")).get("requested_target_count")
                if (row.get("cpp_build_evidence") or row.get("worker_provenance")
                        or row.get("applicable") is True or row.get("applicability_state") == "applicable"
                        or row.get("completed") is True or type(count) is int and count > 0):
                    return True
    return False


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


def _requester_register_matches(row, canonical, identity):
    """An empty review queue cannot erase native candidates during compaction."""
    from nico.assessment_cpp_production_selection import requester_native_context

    if not requester_native_context(identity):
        return True
    if row.get("compact_record") is True:
        raw = _mapping(row.get("finding_summary")).get("raw")
        if type(raw) is not int or raw != row["finding_count"]:
            return False
    register = _mapping(_mapping(canonical.get("assessment")).get("canonical_scanner_finding_register"))
    findings = register.get("findings")
    if register.get("exact_commit_sha") != identity["commit_sha"] or not isinstance(findings, list):
        return False
    total = 0
    for item in findings:
        if not isinstance(item, dict):
            return False
        if item.get("scanner") != "cppcheck":
            continue
        count = item.get("occurrence_count")
        if (type(count) is not int or count < 1 or item.get("exact_commit_sha") != identity["commit_sha"]
                or not _digest(item.get("raw_fingerprint"))
                or item.get("evidence_quality") not in {"exact_source", "source_path", "payload_without_source"}):
            return False
        total += count
    return total == row["finding_count"]


def _qualified(row, canonical, identity):
    build = _mapping(row.get("cpp_build_evidence"))
    provenance = _mapping(row.get("worker_provenance"))
    if (build.get("profile") != PROFILE or not _bound_build(canonical, row) or not _observed_build(row)
            or not all(identity.get(key) for key in ("customer_id", "project_id", "repository"))
            or not _bound_build({"identity": identity}, row)
            or not all(row.get(key) is True for key in ("completed", "verified_for_this_report", "verified_complete"))):
        return False
    projection = _mapping(provenance.get("canonical_projection"))
    artifacts = _mapping(provenance.get("native_artifacts"))
    # Earlier projections merged Clang coverage into Cppcheck completion.
    # The worker dispatches fallback only after an incomplete primary pass.
    if "project-static-clang-fallback" in artifacts:
        return False
    # Reconstruction only emits these fields after checking that the compiler
    # completed every requested context against the source and compilation DB.
    if not _finding_population_matches(row, projection) or not _requester_register_matches(row, canonical, identity):
        return False
    coverage = _mapping(row.get("cppcheck_source_coverage"))
    contexts = coverage.get("required_context_count")
    if (coverage.get("all_repository_configurations_analyzed") is not True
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

    # The protected requester contract requires actual baseline output
    # evidence for new issuance. Historical downloads use the sealed grant.
    if "worker_release" in contract["configuration"]:
        from nico.native_build_report_status import observed_native_objects

        if not observed_native_objects(original):
            return False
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


def _requester_release_matches(identity, contract, row, tree):
    """Recheck before new issuance. Active sealed editions use their original grants."""
    from os import environ
    from nico.assessment_cpp_production_selection import requester_native_context
    from nico.assessment_cpp_release_binding import release_binding
    from nico.github_actions_proof_auth_v1 import expected_release_sha

    provenance = row["worker_provenance"]
    if not requester_native_context(provenance["identity"]):
        return True
    release = release_binding(environ, expected_release_sha())
    provision = _mapping(provenance.get("provisioning"))
    return (release is not None and release["source_sha"] == identity.release_revision
            and contract["configuration"].get("worker_release") == release
            and provenance.get("worker_release") == release
            and provision.get("image_config_id") == release["image_config_id"]
            and provision.get("image_manifest") == release["image_manifest"]
            and provision.get("commit_sha") == identity.revision and provision.get("tree_sha") == tree
            and provision.get("population_sha256") == row["cppcheck_source_coverage"]["population_sha256"])


def _registered_fingerprints_match(original, canonical, identity):
    """Compare the register with the full retained population, including duplicates."""
    from collections import Counter
    from nico.assessment_cpp_production_selection import requester_native_context
    from nico.comprehensive_native_providers_v5 import _normalized_record

    if not requester_native_context(original["worker_provenance"]["identity"]):
        return True
    findings = original["findings"]
    if not findings:
        # _requester_register_matches already checked the exact zero count.
        return True
    expected = Counter(_normalized_record(commit_sha=identity.revision, scanner="cppcheck",
                                          category="static", finding=item)["raw_fingerprint"]
                       for item in findings)
    actual = Counter()
    seen = set()
    for item in canonical["assessment"]["canonical_scanner_finding_register"]["findings"]:
        if item["scanner"] == "cppcheck":
            # Expanded duplicates retain their source fingerprint separately.
            fingerprint = item["raw_fingerprint"]
            if fingerprint in seen:
                return False
            seen.add(fingerprint)
            source = item.get("aggregate_source_fingerprint", fingerprint)
            if not _digest(source):
                return False
            actual[source] += item["occurrence_count"]
    return actual == expected


def _confirmed_worker_result(row, tree, canonical=None):
    """Read the exact completed job and server-published scanner result. Never dispatch."""
    from nico.assessment_cpp_production_selection import requester_native_context
    from nico.assessment_worker_jobs import JobConflict, JobIdentity, WorkerJobs
    from nico.assessment_worker_receipts import validate_contract
    from nico.storage import STORE, PostgresAdapter

    if not isinstance(STORE.adapter, PostgresAdapter):
        return False
    provenance = row["worker_provenance"]
    try:
        identity = JobIdentity(**provenance["identity"])
        if provenance.get("job_id") != identity.job_id:
            return False
        jobs = WorkerJobs(STORE.adapter)
        requester = requester_native_context(provenance["identity"])
        job, scan = jobs.completed_result(identity) if requester else (jobs.get(identity), None)
        if (not job or job.get("status") != "completed" or job.get("receipt_sha256") != row["raw_artifact_sha256"]
                or job.get("native_artifacts") != provenance["native_artifacts"]):
            return False
        # Validate with this release's worker contract parser. A report cannot
        # opt itself into a producer/schema that the installed worker lacks.
        contract = validate_contract(job["contract"])
        if (sha256(canonical_bytes(contract)).hexdigest() != identity.contract_sha256
                or provenance.get("contract_sha256") != identity.contract_sha256
                or provenance.get("release_revision") != identity.release_revision
                or provenance.get("image_digest") != contract["image_digest"]
                or provenance.get("configuration_sha256") != sha256(canonical_bytes(contract["configuration"])).hexdigest()
                or row.get("scanner_tool_version") != contract["tool_version"]
                or contract["configuration"].get("expected_tree_sha") != tree
                or contract["profile"] != PROFILE
                or not _requester_release_matches(identity, contract, row, tree)
                or _mapping(contract["configuration"].get("runtime_scope")).get("schema")
                != "nico.cpp-ctest-sanitizer-scope.v1"):
            return False
        if not requester:
            scan = STORE.adapter.get("scanner_runs", identity.scan_id)
        if (not scan or scan.get("worker_job_id") != identity.job_id
                or scan.get("receipt_sha256") != job["receipt_sha256"] or scan.get("actual_commit_sha") != identity.revision):
            return False
        original = _native_rows(scan, "scanner_results")
        if len(original) != 1:
            return False
        if requester:
            scope = {"scan_id": identity.scan_id, "run_id": identity.run_id,
                     "customer_id": identity.customer_id, "project_id": identity.project_id,
                     "repository": identity.repository_id}
            if (scan.get("snapshot_match") is not True
                    or any(original[0].get(key) != value for key, value in scope.items())
                    or original[0].get("status") != "completed" or original[0].get("completed") is not True
                    or original[0].get("verified_for_this_report") is not True):
                return False
        # publish_receipt writes this row in the transaction that completes the
        # job, after recomputing compiler, CTest and replay data from stored artifacts.
        return (all(original[0].get(key) == row.get(key) for key in (
            "scan_id", "run_id", "commit_sha", "raw_artifact_sha256", "worker_provenance",
            "cppcheck_source_coverage", "cpp_build_evidence", "scanner_tool_version",
            "finding_count"))
            and original[0].get("compact_record") is not True
            and _finding_population_matches(original[0], provenance["canonical_projection"])
            and _registered_fingerprints_match(original[0], canonical, identity)
            and original[0].get("raw_artifact_retention_complete") is True
            and original[0].get("verified_complete") is True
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
    if not tree:
        return False
    retained = _native_rows(_mapping(stages.get("dependency_security_static_analysis")))
    reported = _native_rows(canonical)
    if len(retained) != 1 or len(reported) != 1:
        return False
    # Presentation-only fields can differ across editions; qualification inputs cannot.
    fields = ("run_id", "commit_sha", "scan_id", "repository", "customer_id", "project_id",
              "completed", "verified_for_this_report", "verified_complete", "current_run", "exact_commit_match",
              "execution_observed_for_this_report", "raw_artifact_retention_complete", "raw_artifact_sha256",
              "cpp_build_evidence", "cppcheck_source_coverage", "worker_provenance",
              "scanner_tool_version", "findings", "finding_count", "canonical_findings_projected")
    return (all(retained[0].get(field) == reported[0].get(field) for field in fields)
            and _qualified(reported[0], canonical, identity) and _confirmed_worker_result(reported[0], tree, canonical))


def native_evidence_allows_issuance(record, canonical):
    # Retained runs can predate these schemas. Invalid nested types or missing
    # identities withhold the pair without interrupting ordinary worker progress.
    try:
        return _bound_scope_allows_issuance(record, canonical)
    except (KeyError, TypeError, AttributeError, ValueError):
        return False
