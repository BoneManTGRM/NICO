import hashlib
import json
import subprocess

import pytest

from scripts import operational_proof_receipt as receipts


def file(root, name, raw):
    path = root / name
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_report_component_replacement_rejects_manifest(tmp_path):
    inventory = {}
    for lang in ("en", "es"):
        inventory[lang] = {}
        for key, ext in (("json", "json"), ("markdown", "md"), ("html", "html"), ("csv", "csv"), ("pdf", "pdf")):
            path = tmp_path / f"report-{lang}.{ext}"
            digest = file(tmp_path, path.name, b"private sample")
            inventory[lang][key] = {"path": str(path), "sha256": digest, "size_bytes": 14}
    data = {"immutable_revision": "sha", "client_delivery_allowed": False, "artifact_inventory": inventory}
    data["manifest_sha256"] = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
    file(tmp_path, "phase8-operational-manifest.json", json.dumps(data).encode())
    assert len(receipts.phase8(tmp_path, "sha")) == 64
    (tmp_path / "report-es.pdf").write_bytes(b"changed sample")
    with pytest.raises(ValueError):
        receipts.phase8(tmp_path, "sha")


def test_bandit_binds_findings_to_real_output_and_log(tmp_path):
    raw = file(tmp_path, "bandit-results.json", b'{"errors":[],"results":[{"test":"private"}]}')
    stderr = file(tmp_path, "bandit-stderr.log", b"secret log")
    record = dict(scanner="bandit", commit_sha="sha", exact_commit_match=True, verified_complete=True,
                  status="completed", raw_exit_code=1, finding_count=1, artifact_sha256=raw, stderr_sha256=stderr)
    file(tmp_path, "bandit-execution-record.json", json.dumps(record).encode())
    assert receipts.bandit(tmp_path, "sha") == {"result_sha256": raw, "findings": 1}
    skipped = file(tmp_path, "bandit-results.json", b'{"errors":["skipped"],"results":[{}]}')
    record["artifact_sha256"] = skipped
    file(tmp_path, "bandit-execution-record.json", json.dumps(record).encode())
    with pytest.raises(ValueError, match="skipped"):
        receipts.bandit(tmp_path, "sha")
    (tmp_path / "bandit-results.json").write_text("{}")
    with pytest.raises(ValueError):
        receipts.bandit(tmp_path, "sha")


@pytest.mark.parametrize("configured", [False, True])
def test_node_logs_and_exclusion_are_bound(tmp_path, configured):
    web = tmp_path / "apps/web"
    web.mkdir(parents=True)
    (web / "package.json").write_text("{}")
    if configured:
        (web / "eslint.config.cjs").write_text("module.exports = [];")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "apps/web"], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.name=CI", "-c", "user.email=ci@localhost",
                    "commit", "-qm", "fixture"], cwd=tmp_path, check=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    output = tmp_path / "phase9-node-scanner-evidence"
    output.mkdir()
    ts = {"scanner": "typescript", "commit_sha": revision, "raw_exit_code": 0, "status": "completed",
          "artifact_sha256": file(output, "typescript.log", b"private compiler log")}
    eslint = {"scanner": "eslint", "commit_sha": revision, "configured": False,
              "configuration_files": [], "status": "not_applicable"}
    record = {"immutable_revision": revision, "typescript": ts, "eslint": eslint}
    file(output, "manifest.json", json.dumps(record).encode())
    if configured:
        with pytest.raises(ValueError, match="applicability"):
            receipts.node(output, revision)
        eslint.update(configured=True, configuration_files=["eslint.config.cjs"], status="completed",
                      raw_exit_code=1, artifact_sha256=file(output, "eslint.log", b"private lint result"))
        file(output, "manifest.json", json.dumps(record).encode())
        assert receipts.node(output, revision)["eslint"]["exit"] == 1
        (web / "eslint.config.cjs").write_text("module.exports = {};")
        with pytest.raises(ValueError, match="configuration differs"):
            receipts.node(output, revision)
    else:
        assert receipts.node(output, revision)["eslint"] == {"status": "not_applicable"}
        (output / "typescript.log").write_text("wrong")
        with pytest.raises(ValueError):
            receipts.node(output, revision)
