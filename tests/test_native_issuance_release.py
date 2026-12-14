"""Only new requester issuance requires the currently qualified worker."""
from dataclasses import asdict
import json

import pytest

from nico import native_automated_issuance as issuance
from nico.assessment_worker_jobs import JobIdentity, WORKFLOW, _digest
from nico.storage import STORE
from tests.test_requester_native_enqueue import rows
from tests.test_native_automated_issuance import _native_row
from tests.test_requester_worker_release import RELEASE, TREE, selected, settings


@pytest.mark.parametrize("fault", [None, "legacy", "deployment", "qualification", "receipt",
                                   "provisioned_image", "tree", "population", "scan_status", "snapshot_match",
                                   "run_id", "repository", "customer_id", "project_id", "snapshot_commit_sha",
                                   "scan_id", "scan_status_sql", "scan_tenant_sql", "job_status_sql",
                                   "record_status", "record_verified", "record_scope"])
def test_new_requester_issuance_rechecks_worker_release(rows, monkeypatch, fault):
    plan = selected()
    config = plan["configuration"]
    release = config.pop("worker_release") if fault == "legacy" else config["worker_release"]
    identity = JobIdentity("github-user-1", "github-repository-2", "comprun_5251" + "1"*28,
                           "owned-scan", "owned/control", "c"*40, _digest(plan), RELEASE)
    row = _native_row(dict(customer_id=identity.customer_id, project_id=identity.project_id, run_id=identity.run_id,
                           repository=identity.repository_id, commit_sha=identity.revision))
    provenance = row["worker_provenance"]
    provision = dict(image_config_id=plan["image_digest"], image_manifest=release["image_manifest"],
                     tree_sha=TREE, commit_sha=identity.revision,
                     population_sha256=row["cppcheck_source_coverage"]["population_sha256"])
    provenance.update(identity=asdict(identity), job_id=identity.job_id, contract_sha256=identity.contract_sha256,
                      configuration_sha256=_digest(config), image_digest=plan["image_digest"],
                      release_revision=RELEASE, provisioning=provision)
    if fault != "legacy":
        provenance["worker_release"] = dict(release)
    for key, value in settings().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("nico.github_actions_proof_auth_v1.expected_release_sha",
                        lambda: "f"*40 if fault == "deployment" else RELEASE)
    if fault == "qualification":
        monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID", "999")
    if fault == "receipt":
        provenance["worker_release"]["qualification_artifact_sha256"] = "f"*64
    if fault == "provisioned_image":
        provision["image_manifest"] = release["image_manifest"][:-1] + "b"
    if fault == "tree":
        provision["tree_sha"] = "d"*40
    if fault == "population":
        provision["population_sha256"] = "d"*64
    job = dict(status="completed", receipt_sha256=row["raw_artifact_sha256"],
               native_artifacts=provenance["native_artifacts"], contract=plan)
    adapter, connection = rows
    job.update(job_id=identity.job_id, identity=asdict(identity), workflow=WORKFLOW)
    original = dict(row)
    scan = dict(worker_job_id=identity.job_id, actual_commit_sha=identity.revision, status="complete",
                snapshot_match=True, snapshot_commit_sha=identity.revision, run_id=identity.run_id,
                scan_id=identity.scan_id, repository=identity.repository_id, customer_id=identity.customer_id,
                project_id=identity.project_id, receipt_sha256=job["receipt_sha256"], scanner_results=[original])
    if fault == "scan_status":
        scan["status"] = "cancelled"
    elif fault == "snapshot_match":
        scan["snapshot_match"] = False
    elif fault in {"run_id", "repository", "customer_id", "project_id", "snapshot_commit_sha", "scan_id"}:
        scan[fault] = "other"
    elif fault == "record_status":
        original["status"] = "failed"
    elif fault == "record_verified":
        original["verified_for_this_report"] = False
    elif fault == "record_scope":
        original["project_id"] = "other"
    with connection:
        connection.execute("INSERT INTO client_jobs(job_id,customer_id,project_id,status,payload,created_at,updated_at) "
                           "VALUES(?,?,?,?,?,10,10)", (identity.job_id, identity.customer_id, identity.project_id,
                           "cancelled" if fault == "job_status_sql" else "completed", json.dumps(job)))
        connection.execute("INSERT INTO scanner_runs(scan_id,customer_id,project_id,status,payload,created_at,updated_at) "
                           "VALUES(?,?,?,?,?,10,10)", (identity.scan_id, identity.customer_id,
                           "other" if fault == "scan_tenant_sql" else identity.project_id,
                           "cancelled" if fault == "scan_status_sql" else "complete", json.dumps(scan)))
    monkeypatch.setattr(STORE, "adapter", adapter)
    monkeypatch.setattr(issuance, "_retained_bytes_verified", lambda *args: True)
    assert issuance._confirmed_worker_result(row, TREE) is (fault is None)


@pytest.mark.parametrize("fault", [None, "missing", "other_commit", "count_only", "omitted", "undercounted",
                                   "invalid_count", "unverified_zero", "zero"])
def test_native_population_must_reach_the_same_report_register(monkeypatch, fault):
    from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
    from tests.test_self_serve_report_issuance import owned_source_stages

    identity = dict(customer_id="github-user-1", project_id="github-repository-2",
                    run_id="comprun_5251" + "1"*28, repository="owned/control", commit_sha="c"*40)
    original = _native_row(identity)
    findings = [] if fault in {"unverified_zero", "zero"} else [{"rule_id": "owned"}] * 2
    original.update(findings=findings, finding_count=len(findings))
    original["worker_provenance"]["canonical_projection"]["finding_population_sha256"] = _digest(findings)
    summary = {"by_tool": {"cppcheck": {"raw": len(findings)}}}
    row, = compact_scanner_records(dict(scan_id=original["scan_id"], scanner_results=[original], finding_summary=summary),
                                    commit_sha=identity["commit_sha"])
    stage = {"scanner_execution_records": [row]}
    record = {"identity": identity, "stage_results": {**owned_source_stages(identity["commit_sha"]),
                                                      "dependency_security_static_analysis": stage}}
    candidate = dict(scanner="cppcheck", exact_commit_sha=identity["commit_sha"], occurrence_count=2,
                     raw_fingerprint=_digest("owned"), evidence_quality="source_path")
    register = dict(findings=[candidate] if findings else [], exact_commit_sha=identity["commit_sha"])
    if fault in {"missing", "unverified_zero"}:
        register = {}
    elif fault == "other_commit":
        candidate["exact_commit_sha"] = "d"*40
    elif fault == "count_only":
        candidate["evidence_quality"] = "count_only"
    elif fault == "omitted":
        register["findings"] = []
    elif fault == "undercounted":
        candidate["occurrence_count"] = 1
    elif fault == "invalid_count":
        candidate["occurrence_count"] = 2.0
    canonical = {"identity": identity, "scanner_execution_records": [row],
                 "assessment": {"canonical_scanner_finding_register": register}}
    monkeypatch.setattr(issuance, "_confirmed_worker_result", lambda row, tree, canonical: True)
    assert issuance.native_evidence_allows_issuance(record, canonical) is (fault in {None, "zero"})


def test_equal_count_cannot_substitute_unrelated_native_candidates():
    from nico.comprehensive_candidate_identity_v1 import expand_candidate_identities
    from nico.comprehensive_native_providers_v5 import _normalized_record

    identity = JobIdentity("github-user-1", "github-repository-2", "comprun_5251" + "1"*28,
                           "owned-scan", "owned/control", "c"*40, "e"*64, RELEASE)
    finding = {"rule_id": "owned", "path": "main.c", "line": 8}
    original = {"worker_provenance": {"identity": asdict(identity)}, "findings": [finding, finding]}
    candidate = _normalized_record(commit_sha=identity.revision, scanner="cppcheck",
                                   category="static", finding=finding)
    candidate["occurrence_count"] = 2
    register = {"findings": [candidate], "totals": {"raw": 2, "exact_source": 2}}
    for view in (register, expand_candidate_identities(register)):
        canonical = {"assessment": {"canonical_scanner_finding_register": view}}
        assert issuance._registered_fingerprints_match(original, canonical, identity)
        first = view["findings"][0]
        if len(view["findings"]) > 1:
            second = view["findings"][1]
            view["findings"][1] = dict(first)
            assert not issuance._registered_fingerprints_match(original, canonical, identity)
            view["findings"][1] = second
        key = "aggregate_source_fingerprint" if "aggregate_source_fingerprint" in first else "raw_fingerprint"
        first[key] = _digest("unrelated")
        assert not issuance._registered_fingerprints_match(original, canonical, identity)
