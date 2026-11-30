"""Exercise the exact pre-production step without contacting any host."""
import json
import os
from pathlib import Path
import subprocess

import pytest
import yaml

from scripts.nico_production_ci_fixture import FIXTURE_TREE_SHA, fixture_identity

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/spanish-comprehensive-production-proof.yml"
GATE = "Require exact commissioning before an automatic production assessment"


def steps():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["spanish-comprehensive"]["steps"]


def test_uncommissioned_push_fails_before_any_production_steps_and_keeps_manual_proof():
    ordered = steps()
    index = next(i for i, s in enumerate(ordered) if s["name"] == GATE)
    assert [s["name"] for s in ordered[:index]] == [
        "Check out exact release commit", "Load the authorized production fixture from the release commit"
    ]
    assert ordered[index]["if"] == "github.event_name == 'push'"
    assert ordered[index]["env"] == {
        "PRODUCTION_PROOF_COMMISSION":"${{ vars.NICO_SPANISH_PRODUCTION_PROOF_COMMISSION }}"}
    assert "continue-on-error" not in ordered[index]
    ids = {s.get("id"): s for s in ordered[index + 1:] if "id" in s}
    assert {"spanish_proof", "exclusion_proof", "fresh_browser_matrix"} <= ids.keys()
    assert any(s.get("if") == "failure()" and "statuses/" in s.get("run", "") for s in ordered[index + 1:])
    assert all(s.get("if") == "success()" for s in ordered if s.get("uses", "").startswith("actions/upload-artifact@"))


@pytest.mark.parametrize("damage", [None, "missing", "different_scope", "different_release", "different_fixture",
                                    "different_tree", "different_backend_fixture", "foreign_repo", "wrong_ref",
                                    "previous_run", "previous_attempt", "missing_before", "zero_before",
                                    "missing_object", "forced", "wrong_after", "unrelated_without_commission",
                                    "renamed_requester_without_commission"])
def test_exact_push_commission(tmp_path, damage):
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
                                       cwd=tmp_path, text=True).strip()
    git("init", "-q")
    relevant = tmp_path / "nico/self_serve_candidate/requester_reports.py"
    relevant.parent.mkdir(parents=True)
    relevant.write_text("initial")
    git("add", ".")
    git("commit", "-qm", "base")
    before = git("rev-parse", "HEAD")
    if damage == "unrelated_without_commission":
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
    if damage == "wrong_after":
        event["after"] = before
    if damage == "forced":
        event["forced"] = True
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event))
    url, fixture, _ = fixture_identity()
    fields = ["spanish-comprehensive-five-assessments-v1", sha, url, fixture, FIXTURE_TREE_SHA, "77", "2"]
    wrong = {"different_scope":0, "different_release":1, "different_fixture":3, "different_tree":4,
             "previous_run":5, "previous_attempt":6}
    if damage in wrong:
        fields[wrong[damage]] = "mismatch"
    env = {"PATH":os.environ["PATH"], "PYTHONPATH":str(ROOT), "GITHUB_EVENT_PATH":str(event_file),
           "GITHUB_REPOSITORY":"BoneManTGRM/NICO",
           "GITHUB_REF":"refs/heads/main", "RELEASE_SHA":sha, "GITHUB_RUN_ID":"77", "GITHUB_RUN_ATTEMPT":"2",
           "NICO_PRODUCTION_SMOKE_REPOSITORY":url, "NICO_PRODUCTION_FIXTURE_SHA":fixture,
           "PRODUCTION_PROOF_COMMISSION":"|".join(fields)}
    if damage in {"missing", "unrelated_without_commission", "renamed_requester_without_commission"}:
        del env["PRODUCTION_PROOF_COMMISSION"]
    if damage == "different_backend_fixture":
        env["NICO_PRODUCTION_FIXTURE_SHA"] = "45844ea26825512419e3133745bb7011ec44352c"
    if damage == "foreign_repo":
        env["GITHUB_REPOSITORY"] = "other/NICO"
    if damage == "wrong_ref":
        env["GITHUB_REF"] = "refs/heads/qualification/owned-requester-evidence"
    step = next(s["run"] for s in steps() if s["name"] == GATE)
    result = subprocess.run(["bash", "-e", "-c", step], cwd=tmp_path, env=env, capture_output=True)
    assert (result.returncode == 0) is (damage in {None, "unrelated_without_commission"})
    assert result.stdout == b""
