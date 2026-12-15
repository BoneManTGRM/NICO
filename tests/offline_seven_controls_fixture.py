"""Produce native and published control rows from one offline Git snapshot."""

from nico import comprehensive_native_providers as native
from nico import comprehensive_native_providers_v5 as scoring
from nico import full_source_archive_profile_v1 as archive
from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
from nico.comprehensive_run_record import apply_comprehensive_stage_result
from nico.declared_python_measurement_v1 import SOURCE
from nico.ordinary_scoring_ledgers import publication_scoring_stage, valid_provider_ledger
from nico.scanner_evidence_contract_v2 import _canonical_hash
from nico.snapshot_repository_evidence import collect_snapshot_repository_evidence
from nico.source_function_witness_v1 import load_witness, witness_scope
from tests.offline_declared_policy_fixture import HARNESS, declared_inputs
from tests.source_function_witness_fixture import persisted
from tests.test_compact_scanner_acceptance_transport import scanner_result
from tests.test_comprehensive_native_providers_v5 import _summary
from tests.test_source_architecture_profile_evidence import SnapshotClient, Store


def _scanner_input(context, files, candidates):
    # Two benign validation assertions give the triage producer a real
    # homogeneous QC population. The third observation needs separate review.
    findings = {"bandit": [], "semgrep": []}
    for i, line in enumerate(files[HARNESS].splitlines()[:candidates], 1):
        assert line.startswith("assert ")
        findings["bandit"].append(dict(test_id="B101", filename=HARNESS, line_number=i,
                                       issue_text="Use of assert detected", issue_severity="low",
                                       disposition="review_required"))
    if candidates == 3:
        assert files[SOURCE].startswith("import ")
        findings["semgrep"].append(dict(check_id="offline.import", path=SOURCE, start=dict(line=1, col=1),
                                         extra=dict(message="Review import", severity="high"),
                                         disposition="review_required"))
    by_tool = _summary()
    for tool, rows in findings.items():
        by_tool[tool].update(raw=len(rows), review_required=len(rows))
    results = []
    for tool in by_tool:
        category = ("dependency" if tool in {"pip-audit", "npm-audit", "osv-scanner"}
                    else "secret" if tool in {"gitleaks", "trufflehog"} else "static")
        row = scanner_result(tool)
        row.update(scanner_name=tool, category=category, run_id=context["run_id"], commit_sha=context["commit_sha"],
                   findings=findings.get(tool, []))
        # Hash the actual test input before the production compact projection.
        del row["raw_artifact"], row["artifact_hash"], row["raw_artifact_sha256"]
        row["raw_artifact_sha256"] = _canonical_hash([tool, row["commit_sha"], row["findings"]])
        row["artifact_hash"] = _canonical_hash(row)
        results.append(row)
    return dict(status="complete", scan_id="scan_offline", run_id=context["run_id"],
                actual_commit_sha=context["commit_sha"], snapshot_commit_sha=context["commit_sha"],
                snapshot_match=True, scanner_results=results,
                finding_count=candidates, review_required_finding_count=candidates,
                finding_summary={"by_tool": by_tool}, unavailable_data_notes=[])


def produce_scores(monkeypatch, tmp_path, identity, *, candidates=0, requester_schema=None):
    if type(candidates) is not int or candidates not in (0, 1, 3):
        raise ValueError("Expected 0, 1 or 3 synthetic candidates")
    context, files, tree = declared_inputs(monkeypatch, tmp_path, identity, requester_schema=requester_schema)
    snapshot = dict(context, status="attached", snapshot_id="snapshot_offline",
                    tree_sha=tree[0], captured_at="2026-07-26T01:00:00Z")

    def offline_archive(*args, **kwargs):
        raise OSError("Only the local recursive tree is available")

    with monkeypatch.context() as local:
        local.setattr(archive, "_download_archive", offline_archive)
        repository, complexity = collect_snapshot_repository_evidence(
            context, snapshot, client=SnapshotClient(files, tree=tree), store=Store(),
        )

    context["prior_stage_results"] = {"immutable_repository_snapshot": {"snapshot": snapshot}}
    store, _, _ = persisted(context, repository, complexity, tmp_path)
    record = store.load_without_maintenance(context["run_id"])

    # Use the existing synthetic scanner input for both native scoring and replay.
    scan = _scanner_input(context, files, candidates)
    scan_id = scan["scan_id"]
    records = compact_scanner_records(scan, commit_sha=context["commit_sha"])
    assert len(records) == len(scan["scanner_results"]) and all(r["verified_complete"] for r in records)
    record = apply_comprehensive_stage_result(
        record, stage_id="dependency_security_static_analysis",
        result={"status": scan["status"], "scan_id": scan_id, "scanner_execution_records": records},
    )
    context["prior_stage_results"] = record["stage_results"]
    record = apply_comprehensive_stage_result(
        record, stage_id="ci_cd_architecture_complexity_velocity",
        result=native.technical_analysis_provider(context),
    )
    context["prior_stage_results"] = record["stage_results"]
    witness = load_witness(store, context, for_scoring=True)
    assert witness is not None
    with monkeypatch.context() as local, witness_scope(witness):
        local.setattr(native, "get_scan", {scan_id: scan}.__getitem__)
        result = scoring.canonical_scoring_provider(context)
    assert result["status"] == "complete", result.get("reason")
    assert result["evidence"]["scored_sections"] == 7
    assessment = result["assessment"]
    assert valid_provider_ledger(assessment)
    assert assessment["score_contract"]["score_formula"] == assessment["score_formula"] == result["evidence"]["score_formula"]
    assert len(result["assessment"]["canonical_scanner_finding_register"]["findings"]) == candidates
    record = apply_comprehensive_stage_result(
        record, stage_id="evidence_reconciliation_and_scoring",
        result=result,
    )
    # Issuance independently reprojects the protected, unweighted provider rows.
    context["prior_stage_results"] = record["stage_results"]
    published = publication_scoring_stage(record["stage_results"])
    return context, published["assessment"]


def scored_review_record(monkeypatch, tmp_path, *, candidates=0, language="en",
                         automated=False, receipt_bound=False, navigation_draft=None,
                         requester_run_id=None, requester_schema=None):
    from nico.ordinary_first_party_policy_v1 import attach
    from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
    from nico.v2_premium_report_renderer import _stage
    from tests.test_comprehensive_review_decision_v1 import _review_ready_record
    from tests.test_v2_premium_report_renderer import GENERATED_AT

    identity = dict(run_id="comprun_synthetic_native" if automated else "comprun_review_en",
                    evidence_ledger_id="ledger_synthetic_native" if automated else "ledger-review-1",
                    customer_id="customer-1", project_id="project-1")
    if requester_run_id is not None:
        assert automated and candidates == 0
        identity.update(run_id=requester_run_id, customer_id="github-user-12", project_id="github-repository-78")
    if requester_schema is not None:
        assert requester_run_id is not None and navigation_draft is None and not receipt_bound
    context, published = produce_scores(monkeypatch, tmp_path, identity, candidates=candidates,
                                        requester_schema=requester_schema)
    if candidates:
        from nico.comprehensive_review_decision_v1 import report_package_from_record
        from tests.test_comprehensive_operator_approval_v1 import _aligned_provenance
        from tests.test_phase4_approved_delivery_v4 import _record
        phase4 = report_package_from_record(_record())["json"]["assessment"]
        published["nico_release_provenance"] = _aligned_provenance(context, phase4)

    def build(identity):
        scanner = context["prior_stage_results"]["dependency_security_static_analysis"]
        stage = _stage("architecture_and_data_flow", "Architecture and Data Flow", "Direct Python import rules.")
        canonical = dict(identity=dict(identity, generated_at=GENERATED_AT), generated_at=GENERATED_AT,
                         assessment=dict(published, report_language=language), report_language=language,
                         scanner_execution_records=scanner["scanner_execution_records"], stage_summaries=[stage],
                         canonical_findings=[], roadmap=[])
        if receipt_bound:
            canonical["operator_approval_record_schema"] = "nico.operator_approved_presentation.v2"
            canonical["human_report_export_schema"] = "nico.human_report_export.v1"
        if automated:
            canonical["report_id"] = "synthetic_native"
        attach(canonical, context)
        if navigation_draft:
            return navigation_draft(canonical)
        package = {"json": canonical}
        if requester_run_id is not None:
            package["report_id"] = canonical["report_id"]
        return rebuild_client_artifacts(package)

    return _review_ready_record(report_language=language, context=context, report_builder=build)
