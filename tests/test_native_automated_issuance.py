"""Exercise automated issuance with owned synthetic receipt projections."""
import asyncio
from copy import deepcopy
from hashlib import sha256

import pytest

from nico.assessment_worker_receipts import canonical_bytes
from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
from nico import native_automated_issuance as issuance
from nico.native_automated_issuance import native_evidence_allows_issuance
from nico.self_serve_candidate.download_binding import DownloadUnavailable, Edition, private_download
from nico.self_serve_candidate.issuer_worker import native_issuer_client, reconcile_requester_reports
from tests import test_self_serve_report_issuance as requester
from tests.test_cpp_native_test_binding import config, discovery, proof, validate_evidence


def _digest(value):
    return sha256(canonical_bytes(value)).hexdigest()


def _native_row(identity):
    # The compiler and JUnit summaries are synthetic; binary replay uses the
    # owned native-test controller fixture and its normal evidence validator.
    required = ["integration", "unit"]
    counts = dict(required=required, executed=required, passed=required, skipped=[])
    results = []
    for kind in ("address", "undefined"):
        replay = validate_evidence(proof(group=kind), discovery(group=kind), config(), kind)
        results.append(dict(counts, kind=kind, state="complete", binary_replay=replay,
                            binary_instrumentation_verified=True, ctest_exit_code=0,
                            junit_sha256=_digest(kind + " junit"), compilation_database_sha256=_digest(kind)))
    scope = dict(schema="nico.cpp-ctest-sanitizer-summary.v1", complete=True, error=None,
                 sanitizers_not_executed=[], sanitizers=results)
    digests = {kind: _digest(kind) for kind in ("compiler", "static", "baseline", "runtime")}
    database = _digest("compilation database")
    scan_id, receipt, profile = "owned-scan", _digest("worker receipt"), "cpp-configure-first-v2"
    binding = dict(run_id=identity["run_id"], scan_id=scan_id, revision=identity["commit_sha"],
                   repository_id=identity["repository"], project_id=identity["project_id"],
                   customer_id=identity["customer_id"])
    artifacts = {f"project-{kind}-evidence": {"key": f"project-{kind}-evidence", "sha256": digest,
                                          "storage_backend": "postgres", "artifact_id": "scanartifact_" + digest}
                 for kind, digest in digests.items()}
    for key in ("project-generated-context", "project-static-environment", "project-compilation-database"):
        value = database if key == "project-compilation-database" else _digest(key)
        artifacts[key] = {"key": key, "sha256": value, "storage_backend": "postgres", "artifact_id": "scanartifact_" + value}
    projection = {f"{kind}_native_sha256": digest for kind, digest in digests.items()}
    projection["compilation_database_sha256"] = database
    projection["finding_population_sha256"] = _digest([])
    return dict(
        **{key: identity[key] for key in ("run_id", "commit_sha", "repository", "project_id", "customer_id")},
        scanner_name="cppcheck", tool="cppcheck", status="completed", completed=True, verified_complete=True,
        scanner_tool_version="2.17.1", findings=[], finding_count=0, canonical_findings_projected=True,
        verified_for_this_report=True, execution_observed_for_this_report=True, current_run=True,
        output_capture_complete=True, raw_artifact_capture_complete=True, returncode_valid=True, exit_code=0,
        timed_out=False, output_truncated=False,
        exact_commit_match=True, raw_artifact_retention_complete=True, raw_artifact_sha256=receipt, scan_id=scan_id,
        cppcheck_source_coverage=dict(repository_build_executed=True, all_repository_configurations_analyzed=True,
            required_context_count=2, analyzed_context_count=2, required_contexts_sha256=_digest(["unit", "integration"]),
            analyzed_contexts_sha256=_digest(["unit", "integration"]), population_sha256=_digest("project inputs")),
        worker_provenance=dict(identity=binding, profile=profile, receipt_sha256=receipt,
                               native_artifacts=artifacts, canonical_projection=projection),
        cpp_build_evidence=dict(profile=profile, compiled=True, tests_executed=True, tests_passed=True,
            compilation_database_sha256=database, configured_invocations=2,
            compilation_scope=dict(required_contexts=2, checked_contexts=2, compiler_sha256=digests["compiler"],
                                   database_sha256=database), tests_discovered_count=2,
            tests_executed_count=2, tests_passed_count=2, tests_skipped_count=0,
            baseline_native_evidence=dict(counts, collection_complete=True, tests_passed=True, failed=[],
                native_exit_code=0, junit_sha256=_digest("baseline junit"), ctest_log_sha256=_digest("baseline log"),
                native_evidence_sha256=digests["baseline"]),
            runtime_complete=True, runtime_scope=scope, runtime_summary_sha256=_digest(scope)),
    )


@pytest.mark.parametrize("defect", [
    "compiler", "static", "baseline", "runtime", "database", "environment", "other_commit", "other_run", "different_report", "spurious_zero", "missing_population",
    "partial_compiler", "timed_out", "failed_scanner", "stale_inventory", "missing_asan", "incomplete_ubsan", "failed_replay", "unbound_replay", "failed_baseline", "uncompiled_target", "partial_population",
])
def test_incomplete_retained_or_localized_evidence_blocks_issuance(defect, monkeypatch):
    # Exercise projection validation separately from the mandatory independent
    # worker-store read. A complete-looking projection alone is covered below.
    monkeypatch.setattr(issuance, "_confirmed_worker_result", lambda row, tree, stage: True)
    identity = dict(run_id="owned-run", repository="owned/control", commit_sha="a" * 40,
                    project_id="project", customer_id="customer")
    row = _native_row(identity)
    canonical = {"identity": identity, "scanner_execution_records": [row]}
    stage = {"scanner_execution_records": [row]}
    stages = requester.owned_source_stages(identity["commit_sha"], paths=["CMakeLists.txt", "source.c"])
    record = {"identity": identity, "stage_results": {**stages, "dependency_security_static_analysis": stage}}
    assert native_evidence_allows_issuance(record, canonical)
    build, provenance = row["cpp_build_evidence"], row["worker_provenance"]
    scope = build["runtime_scope"]
    if defect == "partial_compiler":
        build["compilation_scope"]["checked_contexts"] = 1
    elif defect == "timed_out":
        row["timed_out"] = True
    elif defect == "failed_scanner":
        row["status"] = "failed"
    elif defect == "stale_inventory":
        evidence = stages["repository_and_delivery_evidence"]["repository_evidence"]
        evidence["execution_input_manifest"]["snapshot_tree_sha"] = "c" * 40
    elif defect in ("compiler", "static", "baseline", "runtime"):
        del provenance["native_artifacts"][f"project-{defect}-evidence"]
    elif defect == "database":
        provenance["native_artifacts"]["project-compilation-database"]["sha256"] = _digest("other db")
    elif defect == "environment":
        del provenance["native_artifacts"]["project-static-environment"]
    elif defect == "spurious_zero":
        provenance["canonical_projection"]["finding_population_sha256"] = _digest([{"rule_id": "owned"}])
    elif defect == "missing_population":
        del row["findings"]
    elif defect == "other_commit":
        provenance["identity"]["revision"] = "b" * 40
    elif defect == "other_run":
        provenance["identity"]["run_id"] = "other-run"
    elif defect == "different_report":
        stage["scanner_execution_records"] = [deepcopy(row)]
        provenance["receipt_sha256"] = row["raw_artifact_sha256"] = _digest("another receipt")
    elif defect == "missing_asan":
        scope["sanitizers"].pop(0)
    elif defect == "incomplete_ubsan":
        del scope["sanitizers"][1]["binary_replay"]
    elif defect == "failed_replay":
        scope["sanitizers"][0]["binary_replay"]["native_outcomes"][0]["exit_code"] = 7
    elif defect == "unbound_replay":
        scope["sanitizers"][0]["binary_replay"]["native_outcomes"][0]["binary_bound"] = False
    elif defect == "failed_baseline":
        build["baseline_native_evidence"]["native_exit_code"] = 8
    elif defect == "uncompiled_target":
        row["cppcheck_source_coverage"]["analyzed_contexts_sha256"] = _digest(["unit"])
    else:
        scope["sanitizers"][1]["required"] = ["unit"]
    build["runtime_summary_sha256"] = _digest(scope)
    assert not native_evidence_allows_issuance(record, canonical)


def test_report_cannot_claim_new_replay_contract_for_an_existing_baseline_job(monkeypatch):
    from dataclasses import asdict
    from unittest.mock import Mock
    from nico.assessment_worker_jobs import JobIdentity, WorkerJobs
    from nico.storage import PostgresAdapter, STORE
    from tests.test_cpp_configure_first_contract import contract

    plan = contract()
    identity = dict(run_id="owned-run", repository="owned/control", commit_sha="a" * 40,
                    project_id="project", customer_id="customer")
    row = _native_row(identity)
    source = JobIdentity("customer", "project", "owned-run", "owned-scan", "owned/control",
                         identity["commit_sha"], _digest(plan), "b" * 40)
    provenance = row["worker_provenance"]
    provenance.update(identity=asdict(source), job_id=source.job_id, contract_sha256=source.contract_sha256,
                      configuration_sha256=_digest(plan["configuration"]), image_digest=plan["image_digest"],
                      release_revision=source.release_revision)
    job = dict(status="completed", receipt_sha256=row["raw_artifact_sha256"],
               native_artifacts=provenance["native_artifacts"], contract=plan)
    adapter = Mock(spec=PostgresAdapter)
    monkeypatch.setattr(STORE, "adapter", adapter)
    monkeypatch.setattr(WorkerJobs, "get", lambda jobs, identity: job if identity == source else None)
    assert issuance._qualified(row, {"identity": identity}, identity)
    assert not issuance._confirmed_worker_result(row, plan["configuration"]["expected_tree_sha"], {})
    adapter.get.assert_not_called()



@pytest.mark.parametrize(("defect", "target"), [
    ("missing", "compiler"), ("missing", "baseline"), ("missing", "runtime"),
    ("missing", "receipt"), ("changed_bytes", "runtime"), ("other_run", "compiler"),
])
def test_persisted_worker_evidence_is_read_again_before_issuance(tmp_path, monkeypatch, defect, target):
    from dataclasses import asdict
    import gzip
    import sqlite3
    from unittest.mock import Mock
    from nico import scanner_raw_artifact_storage_v1 as storage
    from nico.assessment_cpp_integration import child_binding, parent_scan_id
    from nico.snapshot_scanner_worker import _requested_tool_names
    from nico.assessment_worker_jobs import JobIdentity, WorkerJobs
    from nico.storage import PostgresAdapter, STORE
    from tests.test_cpp_configure_first_contract import owned_ctest_contract

    plan = owned_ctest_contract()
    scope = dict(run_id="owned-run", repository="owned/control", commit_sha="a" * 40,
                 project_id="project", customer_id="customer")
    row = _native_row(scope)
    source = JobIdentity("customer", "project", "owned-run", "owned-scan", "owned/control",
                         scope["commit_sha"], _digest(plan), "b" * 40)
    db = storage.ScannerArtifactStore(lambda: sqlite3.connect(tmp_path / "evidence.sqlite"), dialect="sqlite")
    db.ensure_schema()
    monkeypatch.setattr(storage, "_default_store", lambda: db)
    artifacts = row["worker_provenance"]["native_artifacts"]
    ids = {}
    values = {"cppcheck": "worker receipt", "project-compilation-database": "compilation database",
              "project-generated-context": "project-generated-context", "project-static-environment": "project-static-environment",
              **{f"project-{kind}-evidence": kind for kind in ("compiler", "static", "baseline", "runtime")}}
    for key, value in values.items():
        raw = canonical_bytes(value)
        kind = "receipt" if key == "cppcheck" else value
        compressed = gzip.compress(raw, mtime=0)
        name = "cppcheck" if kind == "receipt" else "cppcheck:" + key
        binding = dict(scope, scan_id=source.scan_id, scanner_name=name)
        digest = sha256(raw).hexdigest()
        ids[kind] = db.put(binding, compressed, digest)
        ref = dict(artifact_id=ids[kind], storage_backend="postgres", sha256=digest,
                   gzip_sha256=sha256(compressed).hexdigest(), gzip_bytes=len(compressed), retained_bytes=len(raw))
        if kind == "receipt":
            row["raw_artifact"] = ref
        else:
            artifacts[key] = dict(ref, key=key)
    row["worker_provenance"].update(identity=asdict(source), job_id=source.job_id, contract_sha256=source.contract_sha256,
                                    configuration_sha256=_digest(plan["configuration"]), image_digest=plan["image_digest"],
                                    release_revision=source.release_revision)
    job = dict(job_id=source.job_id, identity=asdict(source), status="completed",
               receipt_sha256=row["raw_artifact_sha256"], native_artifacts=artifacts, contract=plan)
    ordinary = _requested_tool_names({})
    context = dict(scope, snapshot_commit_sha=source.revision, actual_commit_sha=source.revision,
                   status="complete", snapshot_match=True)
    parent = dict(context, tools_requested=ordinary, scanner_results=[{"tool": name} for name in ordinary])
    parent_id = parent_scan_id(parent, source.contract_sha256, source.release_revision)
    parent["scan_id"] = parent_id
    parent["cpp_worker_child"] = child_binding(parent, source)
    child = dict(context, tools_requested=["cppcheck"], scan_id=source.scan_id, parent_scan_id=parent_id,
                 worker_job_id=source.job_id, receipt_sha256=job["receipt_sha256"], scanner_results=[row])
    adapter = Mock(spec=PostgresAdapter)
    scans = {parent_id: parent, source.scan_id: child}
    adapter.get.side_effect = lambda collection, key: scans.get(key) if collection == "scanner_runs" else None
    monkeypatch.setattr(STORE, "adapter", adapter)
    monkeypatch.setattr(WorkerJobs, "get", lambda jobs, identity: job if identity == source else None)
    compact, = compact_scanner_records(dict(scan_id=source.scan_id, scanner_results=[row]), commit_sha=source.revision)
    assert "canonical_findings_projected" not in compact and compact["raw_findings_embedded"] is False
    stage = dict(scan_id=parent_id, scanner_execution_records=[
        *({"tool": name, "scan_id": parent_id} for name in ordinary), compact,
    ])
    stages = requester.owned_source_stages(source.revision, paths=["CMakeLists.txt", "source.c"])
    record = {"identity": scope, "stage_results": {**stages, "dependency_security_static_analysis": stage}}
    canonical = {"identity": scope, "scanner_execution_records": [deepcopy(compact)]}
    assert native_evidence_allows_issuance(record, canonical)
    # A complete child cannot replace the assessment parent, point to a different
    # worker, or account for a missing ordinary analyzer in the retained stage.
    for replacement in (dict(stage, scan_id=source.scan_id, scanner_execution_records=[compact]),
                        dict(stage, scanner_execution_records=stage["scanner_execution_records"][1:])):
        changed = dict(record, stage_results={**record["stage_results"], "dependency_security_static_analysis": replacement})
        assert not native_evidence_allows_issuance(changed, canonical)
    scans[parent_id] = dict(parent, cpp_worker_child={**parent["cpp_worker_child"], "worker_job_id": "another"})
    assert not native_evidence_allows_issuance(record, canonical)
    scans[parent_id] = parent
    # A Cppcheck observation cannot disappear when the report retains only counts.
    row["findings"].append({"rule_id": "owned_control"})
    assert not native_evidence_allows_issuance(record, canonical)
    row["findings"].clear()
    assert issuance._confirmed_worker_result(row, plan["configuration"]["expected_tree_sha"], stage)
    assert not issuance._confirmed_worker_result(row, "e" * 40, stage)
    for field in ("image_digest", "configuration_sha256", "contract_sha256", "release_revision"):
        mismatch = deepcopy(row)
        mismatch["worker_provenance"][field] = "e" * 64
        assert not issuance._confirmed_worker_result(mismatch, plan["configuration"]["expected_tree_sha"], stage)
    mismatch = deepcopy(row)
    mismatch["scanner_tool_version"] = "another tool version"
    assert not issuance._confirmed_worker_result(mismatch, plan["configuration"]["expected_tree_sha"], stage)
    with db.connect() as conn:
        if defect == "missing":
            conn.execute("DELETE FROM scanner_raw_artifacts WHERE artifact_id=?", (ids[target],))
        elif defect == "changed_bytes":
            conn.execute("UPDATE scanner_raw_artifacts SET gzip_blob=zeroblob(length(gzip_blob)) WHERE artifact_id=?",
                         (ids[target],))
        else:
            conn.execute("UPDATE scanner_raw_artifacts SET run_id='other-run' WHERE artifact_id=?", (ids[target],))
    assert not issuance._confirmed_worker_result(row, plan["configuration"]["expected_tree_sha"], stage)


@pytest.mark.parametrize(("paths", "allowed"), [
    (["src/site.ts", "pyproject.toml"], True),
    (["src/site.ts", "native/helper.c"], False),
    (["docs/archive/sample.cpp"], False),
    (["CMakeLists.txt", "src/custom"], False),
])
def test_ordinary_and_mixed_sources_with_no_native_scanner_record(paths, allowed):
    identity = {"commit_sha": "a" * 40}
    record = {"identity": identity, "stage_results": requester.owned_source_stages(identity["commit_sha"], paths=paths)}
    assert native_evidence_allows_issuance(record, {"identity": identity}) is allowed


@pytest.mark.parametrize("defect", ["missing", "stale_commit", "stale_tree", "checksum", "partial", "unbound_snapshot"])
def test_missing_or_stale_native_scope_cannot_default_to_ordinary(defect):
    identity = {"commit_sha": "a" * 40}
    stages = requester.owned_source_stages(identity["commit_sha"])
    manifest = stages["repository_and_delivery_evidence"]["repository_evidence"]["execution_input_manifest"]
    if defect == "missing":
        del stages["repository_and_delivery_evidence"]
    elif defect == "stale_commit":
        manifest["snapshot_commit_sha"] = "e" * 40
    elif defect == "stale_tree":
        manifest["snapshot_tree_sha"] = "e" * 40
    elif defect == "checksum":
        manifest["manifest_sha256"] = "0" * 64
    elif defect == "partial":
        manifest["inventory_complete"] = False
    else:
        stages["immutable_repository_snapshot"]["snapshot"]["exact_commit_verified"] = False
    if defect in ("stale_commit", "stale_tree", "partial"):
        manifest["manifest_sha256"] = _digest({k: v for k, v in manifest.items() if k != "manifest_sha256"})
    assert not native_evidence_allows_issuance({"identity": identity, "stage_results": stages}, {"identity": identity})


@pytest.mark.parametrize(("language", "variant"), [
    ("en", None), ("es-MX", None), ("en", "cpp-only"), ("es-MX", "c-only"), ("en", "mixed"),
])
def test_worker_corroboration_does_not_replace_the_parent_scan(language, variant, monkeypatch, tmp_path):
    import sqlite3
    from unittest.mock import Mock
    from nico.comprehensive_review_decision_v1 import report_package_from_record
    from scripts.owned_requester_cpp_source import FIXTURES

    worker_confirmed = variant is not None
    if worker_confirmed:
        # Receipt/storage binding has its own real artifact-store regression above.
        monkeypatch.setattr(issuance, "_confirmed_worker_result", lambda row, tree, stage: tree == "b" * 40)
    original_record = requester.eligible_requester_record

    def source_record(identity, report_id, *, scanner):
        raw = _native_row(identity)
        row, = compact_scanner_records(dict(scan_id=raw["scan_id"], scanner_results=[raw]),
                                       commit_sha=identity["commit_sha"])
        native = {
            "tree": "b" * 40,
            "paths": ["CMakeLists.txt", "source.c"],
            "scanner_stage": {"scan_id": scanner["scan_id"], "scanner_execution_records": [scanner, row]},
        }
        return original_record(identity, report_id, scanner=scanner, native=native)

    monkeypatch.setattr(requester, "eligible_requester_record", source_record)
    app, store, record, _, _, _, recipient = requester.issuer_fixture(
        tmp_path, monkeypatch, automatic=True,
        commit=FIXTURES[variant].commit if worker_confirmed else None, language=language,
    )
    policy = requester._enable_issuer(tmp_path, monkeypatch, record)

    async def sweep():
        async with native_issuer_client(app) as client:
            return await reconcile_requester_reports(client, policy=policy)

    canonical = report_package_from_record(record)["json"]
    assert native_evidence_allows_issuance(record, canonical) is worker_confirmed
    if worker_confirmed:
        # Vary only the child evidence in the retained assessment. The parent
        # fixture is intentionally incomplete for end-to-end delivery.
        for field in ("revision", "run_id", None):
            changed = deepcopy(record)
            rows = changed["stage_results"]["dependency_security_static_analysis"]["scanner_execution_records"]
            child, = [row for row in rows if row["scanner_name"] == "cppcheck"]
            if field is None:
                rows.remove(child)
            else:
                binding = child["worker_provenance"]["identity"]
                last = "1" if binding[field][-1] != "1" else "2"
                binding[field] = binding[field][:-1] + last
            assert not native_evidence_allows_issuance(changed, canonical)

    # A corroborated worker row passes its own native predicate. This isolated
    # transport fixture still has just one ordinary analyzer, so neither edition
    # can reach the renderer or obtain a grant.
    renderer = Mock(side_effect=AssertionError("partial parent reached renderer"))
    monkeypatch.setattr(requester.report_issuance, "_prepare_automated_delivery_pdf", renderer)
    result = asyncio.run(sweep())
    assert result["activated"] == 0 and result["blocked"] == 1
    renderer.assert_not_called()
    with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_report_grants").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (0,)
    run_id = record["identity"]["run_id"]
    bound = store.bound_run(run_id, recipient)
    assert store.available_locales(bound) == []
    for locale in ("en", "es-MX"):
        with pytest.raises(DownloadUnavailable):
            private_download(recipient, Edition(run_id, locale), store=store.for_authorized_run(bound))


@pytest.mark.parametrize("stages", [None, {"dependency_security_static_analysis": {"scanner_execution_records": 7}},
                                     {"repository_and_delivery_evidence": {"repository_evidence": {"execution_input_manifest": 3}}}])
def test_malformed_stage_data_withholds_without_raising(stages):
    assert not native_evidence_allows_issuance({"identity": {"commit_sha": "a" * 40}, "stage_results": stages}, {})
