import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from nico import ci_audit_receipt as receipt
from nico import scanner_artifact_scoring as scoring

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = {"repository": "BoneManTGRM/NICO", "commit": "a"*40, "tree": "b"*40, "run_id": "123", "attempt": "2"}


def workflow_steps(name):
    workflow = yaml.safe_load((ROOT / ".github/workflows" / (name + ".yml")).read_text())
    return next(iter(workflow["jobs"].values()))["steps"]


def run_step(tmp, workflow, name, extra_env):
    step = next(s for s in workflow_steps(workflow) if s["name"] == name)
    env = dict(os.environ, PATH=str(Path(sys.executable).parent) + ":" + os.environ["PATH"],
               PYTHONPATH=str(ROOT), GITHUB_REPOSITORY=IDENTITY["repository"],
               GITHUB_RUN_ID=IDENTITY["run_id"], GITHUB_RUN_ATTEMPT=IDENTITY["attempt"])
    return subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=tmp,
                          env={**env, **extra_env}, capture_output=True)


def test_verified_audit_counts_bind_to_observed_run_metadata(tmp_path, monkeypatch):
    (tmp_path / "pip-audit-results.json").write_text(json.dumps({"dependencies": [{"name": "private", "vulns": []}]}))
    (tmp_path / "npm-audit-results.json").write_text(json.dumps({"metadata": {"vulnerabilities": {"total": 3}}}))
    bounded = receipt.build("audit-evidence", tmp_path, IDENTITY)
    assert "private" not in json.dumps(bounded)
    assert bounded["tools"]["npm-audit"]["finding_count"] == 3
    run = {"head_sha": IDENTITY["commit"], "head_commit": {"id": IDENTITY["commit"], "tree_id": IDENTITY["tree"]},
           "run_attempt": 2, "id": 123, "conclusion": "success", "path": ".github/workflows/audit-evidence.yml"}
    artifact = {"name": "audit-evidence-results", "id": 1}
    monkeypatch.setattr(scoring, "_token", lambda: "synthetic")
    monkeypatch.setattr(scoring, "_get_json", lambda url, params=None: {"workflow_runs":[run]} if params else {"artifacts":[artifact]})
    monkeypatch.setattr(scoring, "_artifact_files", lambda *args: {receipt.RECEIPT: bounded})
    bounded["identity"] = dict(IDENTITY)
    def fetch():
        return scoring._fetch_recent_artifacts(IDENTITY["repository"], IDENTITY["commit"])
    assert fetch()[artifact["name"]]["receipt_tools"] == bounded["tools"]
    for field in IDENTITY:
        original = bounded["identity"][field]
        bounded["identity"][field] = "mismatch"
        assert fetch() == {}
        bounded["identity"][field] = original
    run["conclusion"] = "failure"
    assert fetch() == {}
    (tmp_path / "pip-audit-results.json").write_text('{"status":"unavailable"}')
    with pytest.raises((KeyError, ValueError)):
        receipt.build("audit-evidence", tmp_path, IDENTITY)


def test_full_security_receipt_rechecks_all_hashes_and_gate(tmp_path):
    record = {"status": "completed", "finding_count": 0, "artifact": "private.json",
              "artifact_hash": hashlib.sha256(b"[]\n").hexdigest(), "triage": ["private body"]}
    (tmp_path / "private.json").write_bytes(b"[]\n")
    manifest = {"tools": dict.fromkeys(receipt.PROFILES["security-audit"], record),
                "worker_execution_state": "completed", "security_gate": {"status": "passed"},
                "repository": IDENTITY["repository"], "run_id": "123", "trufflehog_capture_contract": "sanitized_v1"}
    path = tmp_path / "scanner-worker-artifact.json"
    (tmp_path / "empty.jsonl").write_bytes(b"")
    manifest["tools"]["trufflehog"] = dict(record, artifact="empty.jsonl", artifact_hash=hashlib.sha256(b"").hexdigest())
    path.write_text(json.dumps(manifest))
    result = receipt.build("security-audit", tmp_path, IDENTITY)
    assert "private" not in json.dumps(result)
    tampered = copy.deepcopy(result)
    tampered["tools"]["bandit"]["extra"] = "source text"
    with pytest.raises(ValueError):
        receipt.validate(tampered, "security-audit", IDENTITY)
    (tmp_path / "private.json").write_bytes(b"{}\n")
    with pytest.raises(ValueError, match="bytes changed"):
        receipt.build("security-audit", tmp_path, IDENTITY)
    manifest["worker_execution_state"] = "failed"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="not complete"):
        receipt.build("security-audit", tmp_path, IDENTITY)


def test_workflow_projections_and_skip_control(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-c", "user.email=ci@example.invalid", "-c", "user.name=CI", "commit",
                    "--allow-empty", "-qm", "owned fixture"], cwd=tmp_path, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    root = tmp_path / "qualification-evidence"
    root.mkdir()
    xml = '<testsuites><testsuite><testcase classname="contract" name="owned">%s</testcase></testsuite></testsuites>'
    for num in (1, 2):
        (root / f"pass-{num}.xml").write_text(xml % "")
    project = lambda: run_step(tmp_path, "frozen-sha-scanner-qualification", "Build independently verifiable manifest", {"FROZEN_SHA":sha})
    assert project().returncode == 0
    body = (tmp_path / "frozen-sha-scanner-qualification.json").read_text()
    assert "testcase" not in body and json.loads(body)["identity"]["commit"] == sha
    (root / "pass-2.xml").write_text(xml % "<skipped/>")
    assert project().returncode != 0
    result = run_step(tmp_path, "phase9-client-delivery-proof", "Generate retained delivery proof", {"PHASE9_REVISION": sha})
    assert result.returncode == 0, result.stderr
    body = (tmp_path / "client-delivery-receipt.json").read_text()
    assert "human" not in body and "proof/report" not in body
    assert json.loads(body)["client_delivery_allowed"] is False


def test_receipt_only_uploaded_files_and_codeql_analysis():
    for workflow, path in {
        "security-audit": receipt.RECEIPT, "audit-evidence": receipt.RECEIPT,
        "phase9-client-delivery-proof": "client-delivery-receipt.json",
        "frozen-sha-scanner-qualification": "frozen-sha-scanner-qualification.json",
    }.items():
        uploads = [s for s in workflow_steps(workflow) if s.get("uses", "").startswith("actions/upload-artifact@")]
        if workflow == "security-audit":
            rejection, verified = uploads
            assert rejection == {
                "name": "Retain encrypted rejection only",
                "if": "failure() && !cancelled() && github.event_name == 'workflow_dispatch' && github.repository_id == '1282576027' && github.actor_id == '235159333' && github.ref == 'refs/heads/qualification/ordinary-provenance-0d96547e' && github.ref_protected && github.run_attempt == '1' && vars.NICO_ORDINARY_AUDIT_HEAD == github.sha && steps.security_gate.outcome == 'failure' && steps.security_gate.outputs.rejection_ready == 'true'",
                "uses": "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
                "with": {
                    "name": "nico-provenance-v3-${{ github.run_id }}-${{ github.run_attempt }}",
                    "path": "${{ runner.temp }}/nico-provenance-v3/receipt.jwe",
                    "retention-days": 1,
                    "if-no-files-found": "error",
                },
            }
            assert verified["name"] == "Retain verified security receipt"
            uploads = [verified]
        assert [s["with"]["path"] for s in uploads] == [path]
        assert all(s.get("if") is None for s in uploads)
    steps = workflow_steps("codeql")
    assert any(s.get("uses", "").startswith("github/codeql-action/analyze@") for s in steps)
    assert not any(s.get("uses", "").startswith("actions/upload-artifact@") for s in steps)


@pytest.mark.parametrize("scanner,step_name,output,body,field", [
    ("semgrep", "Collect Semgrep evidence", "semgrep.json", {"results":[], "errors":[]}, "errors"),
    ("osv-scanner", "Collect OSV Scanner evidence", "osv-scanner.json", {"results":[]}, "status"),
    ("gitleaks", "Collect gitleaks git-history evidence", "gitleaks.json", [], "status"),
    ("bandit", "Collect Bandit evidence", "bandit.json", {"results":[], "errors":[]}, "errors"),
    ("pip-audit", "Collect pip-audit evidence", "pip-audit.json", {"dependencies":[]}, "status"),
])
def test_failed_scanner_with_well_formed_empty_output_stays_unavailable(tmp_path, scanner, step_name, output, body, field):
    stub = tmp_path / scanner
    raw = json.dumps(body)
    stub.write_text("#!" + sys.executable + "\nfrom pathlib import Path\n" +
                    (f"print({raw!r})\n" if scanner == "osv-scanner"
                     else f"Path({output!r}).write_text({raw!r})\n") + "raise SystemExit(2)\n")
    stub.chmod(0o700)
    env = {"PATH": str(tmp_path) + ":" + str(Path(sys.executable).parent) + ":/usr/bin:/bin"}
    if scanner == "semgrep":
        # The workflow now invokes the scope collector and a three-phase
        # freshness projection. A failing collector must never signal success.
        temp = tmp_path / "temp"
        temp.mkdir()
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        (scripts / "__init__.py").touch()
        (scripts / "security_semgrep_scope.py").write_text(
            "import os\nos.execlp('semgrep', 'semgrep')\n")
        (scripts / "security_fresh_projection.py").write_text(
            "from pathlib import Path\nimport sys\n"
            "context = Path('.security-projection-semgrep.json')\n"
            "if sys.argv[1] == 'prepare': context.touch()\n"
            "elif sys.argv[1] == 'capture':\n"
            "    assert context.is_file() and sys.argv[-2:] == ['--exit-code', '2']\n"
            "    Path('captured').touch()\n"
            "else: raise SystemExit(1)\n")
        env.update(RUNNER_TEMP=str(temp), NICO_SEMGREP_CORE=str(stub), GITHUB_OUTPUT=str(temp / "output"))
    if scanner == "pip-audit":
        # Model only the already-qualified constraints input to this collection step.
        wheels = tmp_path / "wheels"
        wheels.mkdir()
        env["NICO_WHEEL_DIR"] = str(wheels)
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        (scripts / "qualified_pillow.py").write_text(
            "import os, sys\nfrom pathlib import Path\n"
            "wheels = Path.cwd() / 'wheels'\n"
            "assert sys.argv[1:] == ['constraints', str(wheels)]\n"
            "assert os.environ['NICO_WHEEL_DIR'] == str(wheels)\n"
            "(wheels / 'audit-constraints.txt').write_text('# fixture only\\n')\n")
        stub.write_text(
            "#!" + sys.executable + "\nimport os, sys\nfrom pathlib import Path\n"
            "assert sys.argv[1:] == ['-r', 'requirements.txt', '--strict', '--format', 'json', '--output', 'pip-audit.json']\n"
            "constraints = Path.cwd() / 'wheels' / 'audit-constraints.txt'\n"
            "assert os.environ['PIP_CONSTRAINT'] == str(constraints)\n"
            "assert os.environ['PIP_ONLY_BINARY'] == ':all:'\n"
            "assert constraints.read_text() == '# fixture only\\n'\n"
            f"Path({output!r}).write_text({raw!r})\n"
            "Path('pip-audit-invoked').touch(exist_ok=False)\n"
            "raise SystemExit(2)\n")
    step = next(i["run"] for i in workflow_steps("security-audit") if i["name"] == step_name)
    subprocess.run(["bash", "-eo", "pipefail", "-c", step], cwd=tmp_path, env=env, check=True, capture_output=True)
    result = json.loads((tmp_path / ("gitleaks-summary.json" if scanner == "gitleaks" else output)).read_bytes())
    if scanner == "semgrep":
        assert (tmp_path / "captured").is_file()
        assert not (temp / "output").exists()
    if scanner == "pip-audit":
        assert (tmp_path / "pip-audit-invoked").is_file()
    if field == "status":
        assert result[field] == "unavailable"
    else:
        assert result[field]
