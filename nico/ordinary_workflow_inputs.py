"""Bind Ordinary delivery inputs to the original workflow bytes without retaining source.

The binding detects stale summaries within trusted snapshot evidence. It grants no
authority to score Architecture, run a workflow, or issue a report.
"""
import hashlib
import json
import re

from nico.full_assessment_ci_evidence import workflow_configuration_controls
from nico.retained_section_measurements_v1 import _scope
from nico.snapshot_execution_inputs import raw_input_record


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _binding(repo):
    workflow = repo["workflow_evidence"]
    manifest = repo["execution_input_manifest"]
    return _digest({
        "manifest_sha256": manifest["manifest_sha256"],
        "workflow_files": workflow["workflow_files"],
        "workflow_file_count": workflow["workflow_file_count"],
        "workflow_configuration_snapshot_sha": workflow["workflow_configuration_snapshot_sha"],
        "explicit_permissions_present": workflow["explicit_permissions_present"],
        "configuration_controls": workflow["configuration_controls"],
    })


def bind_workflow_inputs(repo: dict, workflows: dict[str, str]) -> None:
    """At acquisition, omit the binding for partial, substituted or lossy text."""
    workflow = repo["workflow_evidence"]
    workflow.pop("configuration_binding_sha256", None)
    manifest = repo["execution_input_manifest"]
    paths = sorted(path for path in manifest["inventory_paths"]
                   if path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml")))
    if (not paths or paths != sorted(workflows) or paths != workflow.get("workflow_files")
            or type(workflow.get("workflow_file_count")) is not int or workflow["workflow_file_count"] != len(paths)
            or manifest.get("inventory_complete") is not True or manifest.get("snapshot_identity_verified") is not True
            or workflow.get("workflow_configuration_snapshot_sha") != manifest.get("snapshot_commit_sha")
            or workflow.get("explicit_permissions_present") is not ("permissions:" in "\n".join(workflows.values()).lower())
            or workflow.get("configuration_controls") != workflow_configuration_controls(workflows)):
        return
    for path, text in workflows.items():
        if not text or raw_input_record(text.encode()) != manifest["members"].get(path):
            return
    workflow["configuration_binding_sha256"] = _binding(repo)


def verified_workflow_tree(context: dict, repo: dict, contract: dict) -> str | None:
    """Require the exact snapshot, intact capture and every assessed CI objective."""
    if not _scope(context, repo):
        return None
    snapshot = context["prior_stage_results"]["immutable_repository_snapshot"]["snapshot"]
    tree = snapshot.get("tree_sha")
    commit = context["commit_sha"]
    manifest = repo.get("execution_input_manifest")
    workflow = repo.get("workflow_evidence")
    if (snapshot.get("status") != "attached" or snapshot.get("exact_commit_verified") is not True
            or repo.get("status") != "attached" or not isinstance(tree, str) or not re.fullmatch("[0-9a-f]{40}", tree)
            or repo.get("snapshot_tree_sha") != tree or not isinstance(manifest, dict) or not isinstance(workflow, dict)
            or manifest.get("schema") != "nico.snapshot-execution-inputs.v1"
            or manifest.get("snapshot_commit_sha") != commit or manifest.get("snapshot_tree_sha") != tree
            or manifest.get("inventory_complete") is not True or manifest.get("snapshot_identity_verified") is not True
            or contract.get("configuration_snapshot_sha") != commit or contract.get("expected_commit_sha") != commit
            or contract.get("exact_configuration_match") is not True
            or contract.get("not_assessed_control_objectives") != [] or contract.get("excluded_control_objectives") != []
            or workflow.get("workflow_configuration_assessed", True) is not True
            or workflow.get("permission_control_assessed", True) is not True
            or workflow.get("permission_control_state", "assessed") != "assessed"):
        return None
    try:
        if (workflow.get("configuration_binding_sha256") != _binding(repo)
                or manifest["manifest_sha256"] != _digest({k: v for k, v in manifest.items() if k != "manifest_sha256"})):
            return None
        controls = {k: v for k, v in workflow["configuration_controls"].items() if k != "control_count"}
        controls.update(workflow_files_present=True, exact_configuration_match=True,
                        explicit_permissions_present=workflow["explicit_permissions_present"])
        if (contract.get("control_population") != len(controls) or contract.get("evaluated_control_count") != len(controls)
                or any(type(v) is not bool or contract["score_inputs"][k] is not v
                       or contract["objective_states"][k] != ("passed" if v else "failed")
                       for k, v in controls.items())):
            return None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return tree
