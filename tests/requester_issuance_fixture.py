"""Local issuance fixtures only. No provider claims, network, or release evidence."""
from copy import deepcopy
import gzip
from hashlib import sha256
import json
from pathlib import Path

from nico import comprehensive_scanner_inventory_v1 as inventory
from nico import ordinary_score_policy as rubric
from nico.complete_assessment_gate_v1 import REQUIRED_TOOLS
from nico.comprehensive_native_providers import _section
from nico.comprehensive_native_providers_v3 import _immutable_delivery_score
from nico import comprehensive_native_providers_v4 as scoring
from nico.comprehensive_native_providers_v5 import build_canonical_scanner_finding_register
from nico.candidate_phase1_workload_refinement_v1 import refine_candidate_review_workload
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
from nico.comprehensive_report_package import _stage_summary
from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result
from nico.comprehensive_score_truth_scope_v4 import install_score_truth_scope
from nico.comprehensive_spanish_current_copy_worker_v98 import (
    install_comprehensive_spanish_current_copy_worker_v98,
)
from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
from nico.provider_control_objective_parity_v1 import provider_neutral_immutable_ci_score
from nico.snapshot_repository_evidence import collect_snapshot_repository_evidence
from nico.source_function_witness_v1 import load_witness
from nico.typescript_ast_complexity_v1 import install_typescript_ast_complexity_v1
from tests.test_source_architecture_profile_evidence import SnapshotClient, Store
from tests.test_snapshot_repository_evidence import git_profile
from tests.test_v2_premium_report_renderer import _package

_FILES = {
    "app.py": "import helper\n\ndef run(value):\n    return helper.clean(value)\n",
    "helper.py": "def clean(value):\n    return value.strip()\n",
    ".github/workflows/fixture.yml": (
        "on: push\npermissions: {contents: read}\njobs:\n  check:\n    runs-on: ubuntu-latest\n"
        "    timeout-minutes: 5\n    steps:\n      - run: python -m pytest\n"
    ),
}


class _LocalTree(SnapshotClient):
    def repo_url(self, repository, path=""):
        if path.startswith("/zipball/"):
            raise OSError("no remote archive in the local fixture")
        return super().repo_url(repository, path)


class LocalScans:
    """Same scanner inventory inputs as test_comprehensive_scanner_inventory_v1."""
    def __init__(self, directory, patches):
        self.root = Path(directory) / "issuance-scans"
        self.root.mkdir(mode=0o700)
        self.scans = {}
        patches.setattr(inventory, "DEFAULT_RAW_ROOT", str(self.root))
        patches.setattr(inventory, "get_scan", lambda key: deepcopy(self.scans.get(key)))

    def retain(self, identity, snapshot):
        scope = {k: identity[k] for k in ("run_id", "repository", "customer_id", "project_id", "commit_sha")}
        scan_id = "fixture_" + rubric._digest([scope, snapshot["tree_sha"]])
        scope.update(scan_id=scan_id, snapshot_commit_sha=identity["commit_sha"],
                     snapshot_id=snapshot["snapshot_id"], tree_sha=snapshot["tree_sha"])
        (self.root / scan_id).mkdir(mode=0o700)
        rows = []
        for tool in REQUIRED_TOOLS:
            raw = json.dumps(dict(scope, tool=tool, findings=[], fixture_only=True),
                             sort_keys=True, separators=(",", ":")).encode()
            key = scan_id + "/" + tool + ".gz"
            compressed = gzip.compress(raw, mtime=0)
            (self.root / key).write_bytes(compressed)
            digest = sha256(raw).hexdigest()
            artifact = dict(storage_key=key, sha256=digest, gzip_sha256=sha256(compressed).hexdigest(),
                            retained_bytes=len(raw), gzip_bytes=len(compressed), redacted=True)
            rows.append(dict(scope, tool=tool, scanner_name=tool, status="completed", state="completed",
                             completed=True, verified=True, applicable=True, exact_commit_match=True,
                             current_run=True, required=True,
                             raw_artifact_capture_complete=gzip.decompress((self.root / key).read_bytes()) == raw,
                             execution_observed_for_this_report=True, source_checkout_verified=True,
                             output_capture_complete=True, timed_out=False, output_truncated=False,
                             returncode=0, returncode_valid=True, findings=[], findings_count=0,
                             raw_artifact=artifact, raw_artifact_sha256=digest, artifact_hash=digest,
                             raw_artifact_retention_complete=True, evidence_reference="scanner_runs/" + scan_id))
        scan = dict(scope, actual_commit_sha=identity["commit_sha"], snapshot_match=True,
                    status="complete", scanner_results=rows, tools_requested=list(REQUIRED_TOOLS),
                    tools_run=list(REQUIRED_TOOLS), failed_tools=[], timed_out_tools=[], unavailable_tools=[])
        self.scans[scan_id] = deepcopy(scan)
        return scan


def _assessment(record, storage, repo, complexity, scan):
    identity = record["identity"]
    context = dict(identity, prior_stage_results=record["stage_results"])
    decision = rubric.architecture(context, repo, complexity, witness=load_witness(storage, context))
    assert decision is not None
    workflow = rubric.verified_workflow(repo, repo["workflow_evidence"])
    ci, evidence, findings, contract = provider_neutral_immutable_ci_score(workflow, identity["commit_sha"])
    ci = rubric.same_tree_ci(repo, decision, ci, contract)
    assert type(ci) is int
    architecture = _section("architecture_debt", "Architecture & Technical Debt",
                            decision["accepted_score"], rubric.SCOPE, [decision["evidence_sha256"]])
    architecture["score_input_provenance"] = decision
    velocity, _, _, capacity = _immutable_delivery_score(decision["accepted_score"], ci, {}, workflow)
    capacity.update(version=rubric.CAPACITY, architecture_sha256=decision["evidence_sha256"],
                    workflow_sha256=rubric._digest(repo["ordinary_workflow_binding"]))
    delivery = _section("velocity_complexity", "Delivery Capacity", velocity, rubric.CAPACITY_SCOPE, [])
    delivery["score_contract"] = capacity
    signals = repo["code_signal_evidence"]
    sections = [_section("code_audit", "Code Audit", 96 - min(48, signals["risk_pattern_hits"] * 8),
                         "Fixture source signals", [signals["analysis_version"]])]
    for name, label, tools, weight, cap in (
        ("dependency_health", "Dependency Health", scoring._DEPENDENCY_TOOLS, 18, 72),
        ("secrets_review", "Secrets Review", scoring._SECRET_TOOLS, 25, 75),
        ("static_analysis", "Static Analysis", scoring._STATIC_TOOLS, 16, 64),
    ):
        sections.append(scoring._scanner_section(name, label, scan, tools, summary="Fixture analyzer records",
                                                 material_weight=weight, material_cap=cap))
    sections += [_section("ci_cd", "CI/CD Analysis", ci, "Immutable fixture workflow", evidence, findings),
                 architecture, delivery]
    assessment = _package(identity["report_language"])["json"]["assessment"]
    assessment["sections"] = sections
    scores = rubric._seven(assessment)
    value = round(sum(scores.values()) / len(scores))
    assessment.update(technical_score=value, canonical_evidence_adjusted_score=value)
    assessment["maturity_signal"].update(score=value, presented_score=value)
    register = build_canonical_scanner_finding_register(scan, identity["commit_sha"])
    assessment["canonical_scanner_finding_register"] = refine_candidate_review_workload(register)
    return assessment


def finish(storage, record, scans, report_id, *, browser=False):
    """Persist each real fixture revision before the next stage reads its witness."""
    identity = record["identity"]
    install_typescript_ast_complexity_v1()
    # Match production before the first canonical rebuild, including localized issuance.
    scope = install_score_truth_scope()
    assert scope["bound"] is True and scope["section_score_contracts_preserved"] is True
    # The in-process issuer bypasses both production Spanish renderer bootstraps.
    copy_state = install_comprehensive_spanish_current_copy_worker_v98()
    assert copy_state["status"] in {"installed", "already_installed"}
    assert copy_state["bound"] is True and copy_state["current_report_copy_contract_bound"] is True
    assert copy_state["unknown_prose_still_delegates_fail_closed"] is True
    snapshot = dict(identity, provider="github", status="attached", exact_commit_verified=True,
                    tree_sha=git_profile(_FILES)["tree_sha"], snapshot_id="fixture_" + identity["run_id"],
                    captured_at="2026-09-08T10:00:00Z")
    repo, complexity = collect_snapshot_repository_evidence(
        identity, snapshot, store=Store(), client=_LocalTree(_FILES))
    scan = scans.retain(identity, snapshot)
    start = len(record["completed_stages"])
    assert start <= COMPREHENSIVE_STAGES.index("immutable_repository_snapshot")
    for stage in COMPREHENSIVE_STAGES[start:]:
        result = {"status": "complete", "summary": stage}
        if stage == "immutable_repository_snapshot":
            result.update(snapshot=snapshot)
        elif stage == "repository_and_delivery_evidence":
            result.update(repository_evidence=repo, complexity_evidence=complexity)
        elif stage == "dependency_security_static_analysis":
            result.update(scan_id=scan["scan_id"], scanner=scan)
        elif stage == "evidence_reconciliation_and_scoring":
            assessment = _assessment(record, storage, repo, complexity, scan)
            result.update(assessment=deepcopy(assessment))
        elif stage == FINAL_REPORT_STAGE_ID:
            stage_id = "repository_and_delivery_evidence"
            retained = record["stage_results"][stage_id]
            assert retained["stage_id"] == stage_id
            for field in ("run_id", "repository", "commit_sha", "evidence_ledger_id"):
                assert retained[field] == identity[field]
            summary = _stage_summary(stage_id, retained)
            assert summary["profile_coverage"] == complexity["profile_coverage"]
            document = _package(identity["report_language"])["json"]
            document["identity"].update(identity)
            records = compact_scanner_records(scan, commit_sha=identity["commit_sha"])
            assert sorted(row["scanner_name"] for row in records) == sorted(REQUIRED_TOOLS)
            for row in records:
                retained, = [r for r in scan["scanner_results"] if r["tool"] == row["scanner_name"]]
                assert row["run_id"] == identity["run_id"] and row["scan_id"] == scan["scan_id"]
                assert row["current_run"] and row["verified_complete"] and row["exact_commit_match"]
                assert row["raw_artifact_capture_complete"] and row["commit_sha"] == identity["commit_sha"]
                assert row["raw_artifact_sha256"] == retained["raw_artifact"]["sha256"]
                assert row["evidence_reference"] == "scanner_runs/" + scan["scan_id"]
            document.update(report_id=report_id, assessment=deepcopy(assessment), canonical_findings=[],
                            scanner_execution_records=deepcopy(records),
                            requested_scanner_records=deepcopy(records),
                            stage_summaries=[summary])
            package = rebuild_client_artifacts({"json": document, "report_id": report_id})
            assert rubric._seven(package["json"]["assessment"]) == rubric._seven(assessment)
            result.update(report_package=package, assessment=package["json"]["assessment"])
        elif browser and stage == "client_acceptance_pending":
            result["status"] = "review_required"
        updated = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
        record = storage.save(updated, expected_revision=record["revision"])
    return record
