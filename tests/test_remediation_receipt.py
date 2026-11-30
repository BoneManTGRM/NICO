import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.verify_remediation_receipt import build, SCANS

ROOT = Path(__file__).resolve().parents[1]


def test_real_remediation_manifest_produces_only_bound_receipt(tmp_path):
    private = "private source transcript"
    for name, data in {"osv": {"results": []}, "pip-audit": {"dependencies": []},
                       "npm-audit": {"metadata":{"vulnerabilities":{"total": 0}}, "vulnerabilities": {}},
                       "bandit": {"results":[]}, "semgrep": {"results":[],"errors":[]},
                       "gitleaks": []}.items():
        (tmp_path / SCANS[name][0]).write_text(json.dumps(data))
    (tmp_path / "typescript.log").write_text(private)
    (tmp_path / "trufflehog.jsonl").write_bytes(b"")
    (tmp_path / "complexity-manifest.json").write_text(json.dumps({"status":"attached", "hotspots":[private]}))
    cmd = [sys.executable, "-m", "scripts.build_remediation_manifest"]
    for name, (filename, _) in SCANS.items():
        cmd.extend(["--" + name, str(tmp_path / filename)])
        (tmp_path / (name + ".exit")).write_text("0")
    for name in ("bandit", "semgrep", "typescript"):
        cmd.extend(["--" + name + "-exit", "0"])
    subprocess.run(cmd + ["--output", str(tmp_path / "remediation-manifest.json")], cwd=ROOT, check=True)
    identity = {"repository":"BoneManTGRM/NICO", "commit":"a"*40, "tree":"b"*40, "run_id":"25", "attempt":"2"}
    result = build(tmp_path, identity)
    assert private not in json.dumps(result)
    assert result["client_delivery_allowed"] is False and result["identity"] == identity
    (tmp_path / "osv.exit").write_text("128")
    with pytest.raises(ValueError, match="exit status"):
        build(tmp_path, identity)
    (tmp_path / "osv.exit").write_text("0")
    (tmp_path / "typescript.log").write_text("replaced")
    with pytest.raises(ValueError, match="digest"):
        build(tmp_path, identity)
    (tmp_path / "bandit.json").unlink()
    with pytest.raises(ValueError, match="missing"):
        build(tmp_path, identity)


def test_no_raw_remediation_artifact_or_failure_log_print():
    data = yaml.safe_load((ROOT / ".github/workflows/remediation-evidence.yml").read_text())
    steps = data["jobs"]["remediation-evidence"]["steps"]
    upload = steps[-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["with"]["path"] == "remediation-receipt.json" and "if" not in upload
    validation = steps[-2]["run"]
    assert "verify_remediation_receipt" in validation
    assert "cat remediation-evidence/manifest.stderr" not in validation
