"""Exercise the boundary receipt's normal workflow commands against a controlled runtime."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from scripts import qualify_cpp_worker_container as probe


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/cpp-worker-boundary-qualification.yml"


def runtime_result():
    return {"checks": dict.fromkeys(probe.CHECKS, True),
            "observed_limits": {"cpu.max": "50000 100000", "memory.max": "268435456", "pids.max": "32"}}


@pytest.fixture
def captured(tmp_path):
    # The real collector and verifier use their CLI entry points. Only the Docker runtime
    # is a local test double. The parallel hosted boundary job still runs Docker itself.
    docker = tmp_path / "docker"
    docker.write_text("""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["image", "inspect"]:
    print(json.dumps([{"Id": "sha256:" + "a"*64,
                      "RepoDigests": ["python@sha256:" + "b"*64]}]))
elif args[0] == "start":
    assert "signal.alarm(10)" in sys.stdin.read()
    print(os.environ["TEST_PROBE_RESULT"])
elif args[0] == "create":
    assert "--network=none" in args and "--user=1000:1000" in args and "--cap-drop=ALL" in args
elif args[0] not in ("pull", "rm"):
    sys.exit(81)
""")
    docker.chmod(0o700)
    commit, tree = subprocess.check_output(["git", "show", "-s", "--format=%H %T", "HEAD"],
                                           cwd=ROOT, text=True).split()
    env = dict(os.environ, GITHUB_REPOSITORY="BoneManTGRM/NICO", GITHUB_SHA=commit,
               GITHUB_RUN_ID="247", GITHUB_RUN_ATTEMPT="2", TEST_PROBE_RESULT=json.dumps(runtime_result()),
               PATH=str(tmp_path) + os.pathsep + os.environ["PATH"], PYTHONPATH=str(ROOT / "nico"))
    private = tmp_path / "private.json"
    public = tmp_path / "receipt.json"
    command = [sys.executable, "scripts/qualify_cpp_worker_container.py", "--evidence", str(private)]
    run = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, check=True)
    assert not run.stdout and not run.stderr
    return (private, public, command + ["--verify-receipt", str(public)], env, tree)


def test_real_receipt_cli_projects_only_bounded_verified_observations(captured):
    private, public, command, env, tree = captured
    run = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, check=True)
    assert not run.stdout and not run.stderr
    assert json.loads(public.read_bytes()) == {
        "schema": "nico.cpp_worker_boundary_receipt.v1",
        "identity": {"repository": "BoneManTGRM/NICO", "commit": env["GITHUB_SHA"],
                     "tree": tree, "run_id": "247", "attempt": "2"},
        "status": probe.PASSED, "checks_passed": 12, "image_id": "sha256:" + "a" * 64,
        "probe_sha256": hashlib.sha256(probe.PROBE.encode()).hexdigest(),
        "evidence_sha256": hashlib.sha256(private.read_bytes()).hexdigest(),
    }


@pytest.mark.parametrize(("path", "value"), [
    (("run_attempt",), "1"), (("run_id",), "246"), (("source_sha",), "0" * 40),
    (("repository",), "another/repository"), (("probe_sha256",), "0" * 64),
    (("container_removed",), False), (("exit_code",), False), (("exit_code",), 1),
    (("repository_executed",), True), (("status",), "FAIL"),
    (("result", "checks"), {}), (("result", "checks", "nonroot"), 1),
    (("result", "checks", "network_denied"), False), (("result", "extra"), "private-marker"),
    (("result", "observed_limits", "cpu.max"), "60000 100000"),
    (("result", "observed_limits", "memory.max"), "268435457"),
    (("result", "observed_limits", "pids.max"), "max"),
    (("image_repo_digests",), ["private-marker"]), (("image_id",), "private-marker"),
])
def test_private_capture_mutations_cannot_issue_receipt(captured, path, value):
    private, public, command, env, _ = captured
    data = json.loads(private.read_bytes())
    section = data
    for key in path[:-1]:
        section = section[key]
    section[path[-1]] = value
    private.write_text(json.dumps(data))
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True)
    assert result.returncode and not public.exists()
    assert b"private-marker" not in result.stdout + result.stderr


@pytest.mark.parametrize("body", [b"{'broken':", b'{"result":null,"result":{}}', b"", b" " * 131073],
                         ids=("broken", "duplicate-key", "empty", "oversized"))
def test_rejects_unreadable_and_ambiguous_evidence(tmp_path, body):
    path = tmp_path / "capture.json"
    path.write_bytes(body)
    with pytest.raises(ValueError):
        probe.public_receipt(path, {})


def test_owned_review_runs_both_native_checks_and_releases_only_receipts():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    events = workflow[True]
    assert "branches" not in events["pull_request"]
    assert {"nico/assessment_worker_jobs.py", "nico/assessment_worker_api.py",
            "tests/test_cpp_worker_probe_receipt.py"} <= set(events["pull_request"]["paths"])
    assert events["push"]["branches"] == ["feat/cpp-full-project-capacity"]
    receipt_inputs = {"scripts/verify_cpp_boundary_receipt.py", "nico/ci_audit_receipt.py"}
    assert all(receipt_inputs <= set(events[event]["paths"]) for event in ("push", "pull_request"))
    jobs = workflow["jobs"]
    boundary = jobs["boundary"]
    control = jobs["native-static-control"]
    # Normal qualification still runs; only explicit retained-image promotion is separate.
    promotion = events["workflow_dispatch"]["inputs"]["promote_retained_image"]
    assert promotion["type"] == "boolean" and promotion["default"] is False
    qualification_guard = (
        "github.event_name != 'workflow_dispatch' || inputs.promote_retained_image != true"
    )
    assert boundary["if"] == control["if"] == qualification_guard
    publisher = jobs["promote-retained-image"]
    assert publisher["if"] == (
        "github.event_name == 'workflow_dispatch' && inputs.promote_retained_image == true"
        " && github.repository == 'BoneManTGRM/NICO'"
        " && github.ref == 'refs/heads/release/native-report-seals'"
        " && github.ref_protected == true && github.run_attempt == 1"
    )
    assert publisher["environment"] == "nico-native-image-promotion"
    for job, expected in ((boundary, "cpp-worker-boundary-receipt.json"),
                          (control, "cppcheck-native-control-receipt.json")):
        uploads = [s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")]
        assert [(s["if"], s["with"]["path"]) for s in uploads
                if "github.event_name != 'pull_request'" not in s["if"]] == [("success()", expected)]
    phases = [s.get("run", "") for s in boundary["steps"]]
    assert phases[1].startswith("python3 scripts/qualify_cpp_worker_container.py --evidence ")
    assert '"$RUNNER_TEMP/cpp-worker-boundary-evidence.json"' in phases[1] and "2>&1" in phases[1]
    assert "--verify-receipt cpp-worker-boundary-receipt.json" in phases[2]
    with_repo = [s["with"] for s in control["steps"] if "repository" in s.get("with", {})]
    assert [(s["repository"], s["ref"], s["path"]) for s in with_repo] == [
        ("cppcheck-opensource/cppcheck", "ac9db3069b9f90e81e126a090b99ad456e122cf8", "toolchain/cppcheck")]
    stages = [s["run"] for s in control["steps"] if "run" in s]
    assert any(s.startswith("python -m scripts.qualify_cppcheck_worker_control --image ") and "2>&1" in s for s in stages)
    assert any(s.startswith("python -m scripts.verify_cpp_boundary_receipt") for s in stages)
    assert "github.event_name == 'push'" in jobs["publish-image"]["if"]
    assert "refs/heads/feat/cpp-full-project-capacity" in jobs["publish-image"]["if"]
    assert "publish-image" in jobs["verify-image"]["needs"]
