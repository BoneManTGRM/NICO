"""A Registry revision cannot silently reduce the rules in a clean receipt."""
from contextlib import nullcontext
from types import SimpleNamespace
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts import staged_semgrep_rules as rules


def rule(languages=None):
    return {"id": "offline-observation", "languages": languages or ["python"],
            "severity": "INFO", "message": "Inert generated marker", "pattern": "marker(1929)"}


@pytest.mark.parametrize("payload", [
    b'rules: [{id: a}, {id: a}]',
    b'rules: [{id: a, pattern: first, pattern: second}]',
    b'rules: [{id: a, metadata: {level: 1, level: 2}}]',
    b'rules: []',
])
def test_ambiguous_requested_config_rejected(tmp_path, payload):
    path = tmp_path / "rules.yml"
    path.write_bytes(payload)
    with pytest.raises(ValueError):
        rules.read_requested(path)


def test_only_stock_js_language_rewrite_is_accepted():
    raw = rule(["javascript", "sh"])
    normalized = dict(raw, languages=["bash", "js", "ts"])
    rules.verify_rules({raw["id"]: raw}, {raw["id"]: normalized})
    for changed in ({}, {raw["id"]: dict(normalized, pattern="different()")},
                    {raw["id"]: dict(normalized, languages=["ts"])},
                    {**{raw["id"]: normalized}, "unexpected": rule()}):
        with pytest.raises(ValueError):
            rules.verify_rules({raw["id"]: raw}, changed)


def test_auto_fetch_once_then_real_scan_offline(tmp_path, monkeypatch):
    from scripts import collect_staged_semgrep, verify_staged_semgrep
    exe = shutil.which("semgrep")
    if exe is None:
        pytest.skip("Workflow 21 uses the pinned Semgrep 1.185.0 executable")
    repo = tmp_path / "source"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "original.py").write_text("ordinary = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "original.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture",
                    "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture"], check=True)
    (repo / "generated.py").write_text("marker(1929)\n")
    head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    for k, v in {"GITHUB_SHA": head, "GITHUB_REPOSITORY": "BoneManTGRM/NICO",
                 "GITHUB_RUN_ID": "19", "GITHUB_RUN_ATTEMPT": "1"}.items():
        monkeypatch.setenv(k, v)

    requests = []
    def fetch(url, *, headers, timeout, auth, allow_redirects):
        requests.append(url)
        assert headers["Accept"] == "application/json" and timeout > 0
        assert not allow_redirects
        body = json.dumps({"rule_config": {"rules": [rule()]}}).encode()
        return nullcontext(SimpleNamespace(content=body, status_code=200))
    monkeypatch.setattr(rules.requests, "get", fetch)

    real_run = subprocess.run
    def offline_run(command, **kwargs):
        if Path(str(command[0])) == Path(exe).resolve() and "--config" in command:
            assert Path(command[command.index("--config") + 1]).is_file()
            assert command[command.index("--metrics") + 1] == "off"
        return real_run(command, **kwargs)
    monkeypatch.setattr(subprocess, "run", offline_run)

    bundle = tmp_path / "capture"
    anchor = collect_staged_semgrep.collect(repo, Path(exe), "auto", bundle)
    monkeypatch.setenv("NICO_SEMGREP_CAPTURE_SHA256", anchor)
    results, verified = verify_staged_semgrep.verify_staged_semgrep(bundle, repo)
    assert verified == anchor
    assert requests == [rules.AUTO_RULES_URL]
    assert [entry["path"] for entry in results] == ["generated.py"]
