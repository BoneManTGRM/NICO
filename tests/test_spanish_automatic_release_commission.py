"""Exercise the exact commissioning step against local Git history only."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from scripts.nico_production_ci_fixture import FIXTURE_TREE_SHA, fixture_identity

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/spanish-comprehensive-production-proof.yml"
GATE = "Require exact commissioning before a fresh production assessment"
NICO_URL = "https://github.com/BoneManTGRM/NICO"


def steps():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["spanish-comprehensive"]["steps"]


def test_guard_precedes_every_fresh_proof_and_keeps_read_only_diagnosis_separate():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    # PyYAML resolves the unquoted GitHub Actions key "on" as True.
    assert set(workflow.get("on", workflow.get(True, {}))) == {"workflow_dispatch"}
    jobs = workflow["jobs"]
    assert jobs["spanish-comprehensive"]["needs"] == "post-promotion"
    assert jobs["post-promotion"]["uses"] == "./.github/workflows/require-post-promotion.yml"
    frontend = yaml.safe_load((WORKFLOW.parent / "frontend-production-release-proof.yml").read_text())
    assert set(frontend.get("on", frontend.get(True, {}))) == {"pull_request", "workflow_dispatch"}
    assert set(frontend["jobs"]["production"]["needs"]) == {"contract", "post-promotion"}
    assert frontend["jobs"]["post-promotion"]["uses"] == jobs["post-promotion"]["uses"]
    assert jobs["spanish-comprehensive"]["if"] == "${{ !inputs.diagnostic_run_id }}"
    diagnostic = jobs["blocked-run-diagnostic"]
    assert diagnostic["if"] == "${{ github.event_name == 'workflow_dispatch' && inputs.diagnostic_run_id != '' }}"
    assert all(step.get("name") != GATE for step in diagnostic["steps"])
    ordered = steps()
    index = next(i for i, s in enumerate(ordered) if s["name"] == GATE)
    assert [s["name"] for s in ordered[:index]] == [
        "Check out exact release commit", "Load the authorized production fixture from the release commit"
    ]
    assert "if" not in ordered[index]
    assert ordered[index]["env"] == {
        "PRODUCTION_PROOF_COMMISSION":"${{ vars.NICO_SPANISH_PRODUCTION_PROOF_COMMISSION }}"}
    assert "continue-on-error" not in ordered[index]
    ids = {s.get("id"): s for s in ordered[index + 1:] if "id" in s}
    assert {"spanish_proof", "spanish_recovery", "exclusion_proof", "fresh_browser_matrix"} <= ids.keys()
    assert any(s.get("if") == "failure()" and "statuses/" in s.get("run", "") for s in ordered[index + 1:])
    assert all(s.get("if") == "success()" for s in ordered if s.get("uses", "").startswith("actions/upload-artifact@"))


@pytest.mark.parametrize(("event_name", "damage"), [
    *(("push", case) for case in (
        None, "missing", "different_scope", "different_release", "different_repository",
        "different_fixture", "different_tree", "different_backend_fixture", "foreign_repo",
        "wrong_ref", "previous_run", "previous_attempt", "missing_before", "zero_before",
        "missing_object", "nonancestor", "forced", "wrong_after", "unrelated_without_commission",
        "unrelated_commissioned", "renamed_requester_without_commission", "foreign_pin", "checked_in_pin",
    )),
    *(("workflow_dispatch", case) for case in (
        None, "missing", "foreign_pin", "foreign_repo", "wrong_ref", "wrong_checkout", "previous_attempt",
        "different_release", "previous_run",
        "checked_in_pin",
    )),
    ("pull_request", None),
])
def test_exact_commission(tmp_path, event_name, damage, monkeypatch):
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
                                       cwd=tmp_path, text=True).strip()
    git("init", "-q")
    relevant = tmp_path / "nico/self_serve_candidate/requester_reports.py"
    relevant.parent.mkdir(parents=True)
    relevant.write_text("initial")
    git("add", ".")
    git("commit", "-qm", "local fixture")
    fixture = git("rev-parse", "HEAD")
    tree = git("rev-parse", "HEAD^{tree}")
    url = "https://github.com/example/foreign-fixture" if damage == "foreign_pin" else NICO_URL
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "__init__.py").touch()
    shutil.copyfile(ROOT / "scripts/requester_ci_scope.py", scripts / "requester_ci_scope.py")
    if damage == "checked_in_pin":
        shutil.copyfile(ROOT / "scripts/nico_production_ci_fixture.py", scripts / "nico_production_ci_fixture.py")
        url, fixture, _ = fixture_identity()
        tree = FIXTURE_TREE_SHA
    else:
        # Exercise the success path without committing a production fixture selection.
        (scripts / "nico_production_ci_fixture.py").write_text(
            f"FIXTURE_TREE_SHA = {tree!r}\n"
            f"def fixture_identity():\n    return {url!r}, {fixture!r}, {fixture!r}\n"
        )
    git("add", ".")
    git("commit", "-qm", "base")
    before = git("rev-parse", "HEAD")
    if damage in {"unrelated_without_commission", "unrelated_commissioned"}:
        (tmp_path / "README.md").write_text("unrelated")
    elif damage == "renamed_requester_without_commission":
        relevant.rename(tmp_path / "unrelated.txt")
    else:
        relevant.write_text("updated")
    git("add", "-A")
    git("commit", "-qm", "release")
    sha = git("rev-parse", "HEAD")
    event = {"ref":"refs/heads/main", "before":before, "after":sha, "forced":False}
    if damage == "missing_before":
        del event["before"]
    if damage == "zero_before":
        event["before"] = "0"*40
    if damage == "missing_object":
        event["before"] = "9"*40
    if damage == "nonancestor":
        event["before"] = git("commit-tree", tree, "-m", "distinct history")
    if damage == "wrong_after":
        event["after"] = before
    if damage == "forced":
        event["forced"] = True
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event if event_name == "push" else {"ref": "refs/heads/main"}))
    fields = ["spanish-comprehensive-five-assessments-v1", sha, url, fixture, tree, "77", "2"]
    wrong = {"different_scope":0, "different_release":1, "different_repository":2, "different_fixture":3,
             "different_tree":4, "previous_run":5, "previous_attempt":6}
    if damage in wrong:
        fields[wrong[damage]] = "mismatch"
    env = {"PATH":os.environ["PATH"], "GITHUB_EVENT_PATH":str(event_file),
           "GITHUB_REPOSITORY":"BoneManTGRM/NICO", "GITHUB_EVENT_NAME":event_name, "GITHUB_SHA":sha,
           "GITHUB_REF":"refs/heads/main", "RELEASE_SHA":sha, "GITHUB_RUN_ID":"77", "GITHUB_RUN_ATTEMPT":"2",
           "NICO_PRODUCTION_SMOKE_REPOSITORY":url, "NICO_PRODUCTION_FIXTURE_SHA":fixture,
           "PRODUCTION_PROOF_COMMISSION":"|".join(fields)}
    if damage in {"missing", "unrelated_without_commission", "renamed_requester_without_commission"}:
        del env["PRODUCTION_PROOF_COMMISSION"]
    if damage == "different_backend_fixture":
        env["NICO_PRODUCTION_FIXTURE_SHA"] = before
    if damage == "foreign_repo":
        env["GITHUB_REPOSITORY"] = "other/NICO"
    if damage == "wrong_ref":
        env["GITHUB_REF"] = "refs/heads/qualification/owned-requester-evidence"
    if damage == "wrong_checkout":
        env["GITHUB_SHA"] = before
    step = next(s["run"] for s in steps() if s["name"] == GATE)
    result = subprocess.run(["bash", "-e", "-c", step], cwd=tmp_path, env=env, capture_output=True)
    allowed = event_name in {"push", "workflow_dispatch"} and (
        damage in {None, "unrelated_commissioned"} or (damage == "checked_in_pin" and url == NICO_URL)
    )
    assert (result.returncode == 0) is allowed
    assert result.stdout == b""
    if event_name == "workflow_dispatch" and damage is None:
        # The exact Spanish commission just passed independently. Its run and
        # attempt must also match the pair for this same synthetic checkout.
        from nico import production_release_gate as gate

        repo = "BoneManTGRM/NICO"
        en = "Frontend Production Release Proof"
        es = "Spanish Comprehensive Production Proof"
        runs = [
            dict(repository={"full_name": repo}, head_repository={"full_name": repo},
                 head_branch="main", head_sha=sha, event=event_name, status="completed",
                 conclusion="success", name=name, path=gate.PRODUCTION_PROOFS[name],
                 workflow_id=workflow, id=run, run_attempt=attempt)
            for name, workflow, run, attempt in (
                (en, 401, 71, 1), (es, 402, int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])),
            )
        ]
        assert not gate.reconciled_proofs(repo, sha, runs)
        pair = {en: (401, 71, 1), es: (402, 77, 2)}
        monkeypatch.setattr(gate, "_protected_reconciliation",
                            lambda r, s: pair if (r, s) == (repo, sha) else None)
        assert set(gate.reconciled_proofs(repo, sha, runs)) == {en, es}
