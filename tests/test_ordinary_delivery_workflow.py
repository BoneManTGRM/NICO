"""Delivery needs both an independent Architecture decision and complete original workflow inputs."""
import pytest

from nico import comprehensive_native_providers as legacy, comprehensive_native_providers_v3 as scoring
from nico import provider_control_objective_parity_v1 as parity
from nico.full_assessment_ci_evidence import workflow_configuration_controls
from nico.snapshot_execution_inputs import execution_input_manifest, raw_input_record
from nico.snapshot_repository_evidence import _workflow_summary
from tests.test_comprehensive_native_providers_v2 import _context, _repo, _scan

PATH = ".github/workflows/check.yml"
BODY = "name: check\non: push\njobs: {}\n"


def _source():
    context = _context()
    snapshot = {**{k: context[k] for k in ("customer_id", "project_id", "repository", "run_id", "commit_sha")},
                "snapshot_id": "snapshot", "tree_sha": "b" * 40, "status": "attached", "exact_commit_verified": True}
    context["prior_stage_results"]["immutable_repository_snapshot"] = {"snapshot": snapshot}
    workflows = {PATH: BODY}
    profile = {"tree_paths": [PATH, "main.py"], "files": workflows, "tree_sha": snapshot["tree_sha"],
               "tree_truncated": False, "tree_collection_succeeded": True,
               "raw_input_records": {PATH: raw_input_record(BODY.encode())}}
    ci = {"configuration_controls": workflow_configuration_controls(workflows)}
    repo = {**_repo(), **snapshot, "evidence_id": "repo", "snapshot_commit_sha": snapshot["commit_sha"],
            "snapshot_tree_sha": snapshot["tree_sha"],
            "execution_input_manifest": execution_input_manifest(profile, snapshot),
            "workflow_evidence": _workflow_summary(workflows, [], ci, snapshot["commit_sha"])}
    return context, snapshot, repo, workflows


def test_verified_control_absence_is_distinct_from_an_unknown_workflow(monkeypatch):
    from nico.ordinary_workflow_inputs import bind_workflow_inputs
    context, snapshot, repo, workflows = _source()
    bind_workflow_inputs(repo, workflows)
    monkeypatch.setattr(legacy, "_repo", lambda _: repo)
    monkeypatch.setattr(legacy, "_scan", lambda _: _scan())
    monkeypatch.setattr(legacy, "_complexity", lambda _: {})
    monkeypatch.setattr(scoring, "_immutable_ci_score", parity.provider_neutral_immutable_ci_score)

    def evaluate():
        result = scoring.canonical_scoring_provider(context)["assessment"]
        sections = {s["id"]: s for s in result["sections"]}
        delivery = sections["velocity_complexity"]
        assert delivery["presented_score"] is None
        assert result["score_contract"]["scored_population"]["scored_section_count"] == 5
        scores = {k: v["presented_score"] for k, v in sections.items()}
        return scores, delivery["score_contract"]["verified_workflow_tree_sha"]

    supported, tree = evaluate()
    assert tree == snapshot["tree_sha"]
    assert supported["ci_cd"] is not None
    snapshot["tree_sha"] = "c" * 40
    assert evaluate() == (supported, None)


@pytest.mark.parametrize("change", [
    "unverified_snapshot", "wrong_run", "wrong_commit", "wrong_tree", "missing_manifest", "manifest_drift",
    "unobserved_workflow", "mismatched_bytes", "missing_control", "unassessed", "bool_count",
    "withdrawn_control", "drifted_value", "missing_permission", "missing_receipt",
    "unknown_permission", "permission_contradiction",
])
def test_incomplete_or_unbound_inputs_do_not_qualify(change):
    from nico.ordinary_workflow_inputs import bind_workflow_inputs, verified_workflow_tree
    context, snapshot, repo, workflows = _source()
    workflow = repo["workflow_evidence"]
    if change == "unobserved_workflow":
        workflows.clear()
    if change == "mismatched_bytes":
        workflows[PATH] += "# changed"
    if change == "missing_control":
        del workflow["configuration_controls"]["matrix"]
    if change == "missing_permission":
        del workflow["explicit_permissions_present"]
    if change == "unknown_permission":
        workflow["permission_control_state"] = "unknown"
    if change == "permission_contradiction":
        workflow.update(permission_control_assessed=True, permission_control_state="not_assessed")
    if change == "bool_count":
        workflow["workflow_file_count"] = True
    if change != "missing_receipt":
        bind_workflow_inputs(repo, workflows)
    if change == "unverified_snapshot":
        snapshot["exact_commit_verified"] = 1
    if change == "wrong_run":
        repo["run_id"] = "other"
    if change == "wrong_commit":
        workflow["workflow_configuration_snapshot_sha"] = "f" * 40
    if change == "wrong_tree":
        repo["snapshot_tree_sha"] = "e" * 40
    if change == "missing_manifest":
        del repo["execution_input_manifest"]
    if change == "manifest_drift":
        repo["execution_input_manifest"]["inventory_paths"].append(".github/workflows/extra.yml")
    if change == "withdrawn_control":
        workflow["configuration_control_states"] = {"matrix": "not_assessed"}
    if change == "drifted_value":
        workflow["configuration_controls"]["cache"] = True
    _, _, _, contract = parity.provider_neutral_immutable_ci_score(workflow, context["commit_sha"])
    if change == "unassessed":
        contract["evaluated_control_count"] -= 1
    assert verified_workflow_tree(context, repo, contract) is None


@pytest.mark.parametrize('truncated', [False, True])
def test_snapshot_collector_only_binds_complete_workflow_inventory(truncated):
    from nico.ordinary_workflow_inputs import verified_workflow_tree
    from nico.snapshot_repository_evidence import collect_snapshot_repository_evidence
    from tests.test_snapshot_repository_evidence import FakeSnapshotClient, _context, _snapshot

    context = _context()
    snapshot = {**_snapshot(context), "exact_commit_verified": True}
    context.update(commit_sha=snapshot["commit_sha"],
                   prior_stage_results={"immutable_repository_snapshot": {"snapshot": snapshot}})
    client = FakeSnapshotClient(tree_truncated=truncated)
    repo, _ = collect_snapshot_repository_evidence(context, snapshot, client=client)
    workflow = repo["workflow_evidence"]
    _, _, _, contract = parity.provider_neutral_immutable_ci_score(workflow, context["commit_sha"])
    assert verified_workflow_tree(context, repo, contract) == (None if truncated else snapshot["tree_sha"])
