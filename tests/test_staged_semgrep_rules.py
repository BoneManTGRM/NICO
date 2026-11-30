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
    def fetch(self, url, *, headers, timeout, allow_redirects):
        requests.append(url)
        assert self.auth is rules._anonymous
        assert headers["Accept"] == "application/json" and timeout > 0
        assert len(headers["X-Semgrep-Scan-ID"]) == 36
        assert not allow_redirects
        config = {"rules": [dict(rule(), metadata={"inert_number": 1e-8})], "missed": 2}
        body = json.dumps({"rule_config": config, "missed": 2}).encode()
        return nullcontext(SimpleNamespace(content=body, status_code=200))
    monkeypatch.setattr(rules.requests.Session, "get", fetch)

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



@pytest.mark.parametrize(("location", "allowed"), [
    ("/c/auto/", True), ("https://app.semgrep.dev/c/auto", True),
    ("https://not-semgrep.invalid/c/auto", False),
    ("http://semgrep.dev/c/auto", False),
    ("https://user@semgrep.dev/c/auto", False),
    ("https://semgrep.dev:8080/c/auto", False),
    (None, False),
])
def test_auto_follows_only_first_party_https_redirects(monkeypatch, location, allowed):
    calls = []
    def fetch(self, url, *, headers, timeout, allow_redirects):
        assert self.auth is rules._anonymous and not allow_redirects
        calls.append((url, headers["X-Semgrep-Scan-ID"]))
        if len(calls) == 1:
            return nullcontext(SimpleNamespace(status_code=302, headers={"Location": location}))
        return nullcontext(SimpleNamespace(status_code=200,
                           content=b'{"rules":[{"id":"redirect-fixture"}]}'))
    monkeypatch.setattr(rules.requests.Session, "get", fetch)
    if allowed:
        assert "redirect-fixture" in rules._configs(rules._registry_config())
        assert len(calls) == 2 and calls[0][1] == calls[1][1]
    else:
        with pytest.raises(ValueError, match="^registry-redirect-rejected$"):
            rules._registry_config()
        assert len(calls) == 1


@pytest.mark.parametrize("code", [403, 429, 503])
def test_auto_never_freezes_denied_or_unavailable_config(monkeypatch, tmp_path, code):
    def fetch(self, url, **kwargs):
        return nullcontext(SimpleNamespace(status_code=code, content=b"private server detail"))
    monkeypatch.setattr(rules.requests.Session, "get", fetch)
    output = tmp_path / "config.yml"
    with pytest.raises(ValueError, match=fr"^registry-http-{code}$"):
        rules.freeze_config("auto", output)
    assert not output.exists()



@pytest.mark.parametrize("raw", [
    b'{"rules":[{"id":"fixture"}],"missed":-1}',
    b'{"rules":[{"id":"fixture"}],"missed":false}',
    b'{"rules":[{"id":"fixture"}],"missed":"0"}',
])
def test_malformed_pro_advisory_fails_closed(raw):
    with pytest.raises(ValueError, match="^invalid-registry-pro-advisory$"):
        rules._configs(raw)


def test_json_exponent_keeps_numeric_type():
    found = rules._configs(b'{"rules":[{"id":"fixture","metadata":{"inert":1e-8}}],"missed":0}')
    assert type(found["fixture"]["metadata"]["inert"]) is float
    normalized = {"fixture": dict(found["fixture"], languages=["python"])}
    rules.verify_rules(normalized, normalized)
    with pytest.raises(ValueError, match="^requested-rule-changed$"):
        rules.verify_rules(normalized, {"fixture": dict(normalized["fixture"], metadata={"inert": "1e-8"})})



def test_positive_pro_advisory_never_excuses_missing_ce_rule():
    planned = rules._configs(b'{"rules":[{"id":"fixture","languages":["python"]}],"missed":42}')
    assert set(planned) == {"fixture"}
    with pytest.raises(ValueError, match="^requested-rule-omitted-or-added$"):
        rules.verify_rules(planned, {})
