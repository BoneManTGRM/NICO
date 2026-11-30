"""Workflow 21 evidence, using an offline stock Semgrep and generated targets."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import build_remediation_manifest, verify_remediation_receipt


PYTHON_RULE = "python.boto3.security.hardcoded-token.hardcoded-token"
POSITIVE = "remediation-evidence/generated_positive.py"
NEGATIVE = "remediation-evidence/generated_control.py"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_bytes())


def fixture_rule():
    # Test-owned equivalent prerequisite for the reviewed Python predicate.
    # No Registry distribution or override of the production table is needed.
    return {
        "id": PYTHON_RULE,
        "languages": ["python"],
        "severity": "ERROR",
        "message": "Inert generated input",
        "mode": "taint",
        "pattern-sources": [{"pattern": '"..."'}],
        "pattern-sinks": [{"patterns": [
            {"pattern": "$C(..., aws_session_token=$VALUE, ...)"},
            {"focus-metavariable": "$VALUE"},
        ]}],
    }


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def seed_other_scanners(evidence):
    for filename, payload in {
        "osv.json": {"results": []},
        "pip-audit.json": {"dependencies": []},
        "npm-audit.json": {"metadata": {"vulnerabilities": {"total": 0}}, "vulnerabilities": {}},
        "bandit.json": {"results": []},
        "gitleaks.json": [],
        "complexity-manifest.json": {"status": "attached", "hotspots": []},
    }.items():
        write_json(evidence / filename, payload)
    (evidence / "trufflehog.jsonl").write_bytes(b"")
    (evidence / "typescript.log").write_text("private compiler transcript\n")
    for name in verify_remediation_receipt.SCANS:
        if name != "semgrep":
            (evidence / (name + ".exit")).write_text("0\n")


def build_manifest(root, repo, stages, anchor):
    args = ["build_remediation_manifest", "--repo", str(repo),
            "--staged-semgrep", str(stages), "--staged-semgrep-sha256", anchor,
            "--bandit-exit", "0", "--typescript-exit", "0",
            "--output", str(root / "remediation-manifest.json")]
    for name, (filename, _) in verify_remediation_receipt.SCANS.items():
        if name != "semgrep":
            args += ["--" + name, str(root / filename)]
    with patch.object(sys, "argv", args):
        assert build_remediation_manifest.main() == 0


def build_receipt(root, repo, stages, anchor, identity):
    return verify_remediation_receipt.build(root, identity, repo=repo, staged_semgrep=stages,
                                           staged_semgrep_sha256=anchor)


@pytest.fixture(scope="module")
def collected(tmp_path_factory):
    from scripts import collect_staged_semgrep, staged_semgrep_predicates

    cli = shutil.which("semgrep")
    if cli is None:
        pytest.skip("put the Workflow 21 Semgrep 1.185.0 executable on PATH")
    version = subprocess.check_output([cli, "--version"], text=True).strip()
    assert version == "1.185.0", "Workflow 21 integration tests require Semgrep 1.185.0"
    private = tmp_path_factory.mktemp("workflow21")
    repo = private / "checkout"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "tracked.py").write_text("def untouched():\n    return marker_for_workflow_21()\n")
    git(repo, "add", "tracked.py")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "Tracked workflow fixture")
    identity = {"repository": "BoneManTGRM/NICO", "commit": git(repo, "rev-parse", "HEAD"),
                "tree": git(repo, "rev-parse", "HEAD^{tree}"), "run_id": "123", "attempt": "1"}

    # These are created by preceding workflow steps after checkout, before planning.
    evidence = repo / "remediation-evidence"
    evidence.mkdir()
    (repo / POSITIVE).write_text(
        'def observation(consumer):\n'
        '    return consumer(aws_session_token="AZbyCXdwEVfuGTisHQkpJMonLKqvNRszOPta")\n'
    )
    (repo / NEGATIVE).write_text("def control():\n    return 'ordinary value'\n")
    seed_other_scanners(evidence)
    original = fixture_rule()
    registry = os.environ.get("NICO_TEST_FROZEN_RULES")
    if registry:
        # Optional offline replay against the actual reviewed rule, without a test override.
        original = next(r for r in read_json(Path(registry))["rules"] if r["id"] == PYTHON_RULE)
    config = private / "rules.json"
    write_json(config, {"rules": [original, {
        "id": "workflow21-marker", "languages": ["python"], "message": "Tracked marker",
        "severity": "INFO", "pattern": "marker_for_workflow_21()",
    }]})
    stages = private / "stages"
    env = {
        "GITHUB_SHA": identity["commit"], "GITHUB_REPOSITORY": identity["repository"],
        "GITHUB_RUN_ID": identity["run_id"], "GITHUB_RUN_ATTEMPT": identity["attempt"],
        "SEMGREP_ENABLE_VERSION_CHECK": "0", "SEMGREP_SEND_METRICS": "off",
    }
    with pytest.MonkeyPatch.context() as monkey:
        monkey.chdir(repo)
        for name, value in env.items():
            monkey.setenv(name, value)
        if not registry:
            encoded = json.dumps(original, sort_keys=True, separators=(",", ":")).encode()
            monkey.setitem(staged_semgrep_predicates.RULE_HASHES, PYTHON_RULE,
                           hashlib.sha256(encoded).hexdigest())
        anchor = collect_staged_semgrep.collect(repo, Path(cli), str(config), stages)
        monkey.setenv("NICO_SEMGREP_CAPTURE_SHA256", anchor)
        build_manifest(evidence, repo, stages, anchor)
        receipt = build_receipt(evidence, repo, stages, anchor, identity)
        yield repo, evidence, stages, anchor, identity, receipt


def target_path(entry):
    return entry[1]["path"]["fpath"]


def named_stage(stages, rule_id):
    record, = (item for item in read_json(stages / "manifest.json")["stages"]
               if item["name"] != "rest" and item["rule_ids"] == [rule_id])
    return stages / "stages" / record["name"]


def test_generated_files_and_verified_private_findings(collected):
    from scripts.verify_staged_semgrep import verify_staged_semgrep

    repo, evidence, stages, anchor, _, receipt = collected
    assert not git(repo, "ls-files", POSITIVE, NEGATIVE)
    full_paths = {target_path(entry) for entry in read_json(stages / "full/targets.json")[1]}
    assert {POSITIVE, NEGATIVE, "tracked.py"} <= full_paths
    scope = named_stage(stages, PYTHON_RULE)
    decided = read_json(stages / "decisions.json")[PYTHON_RULE]
    assert NEGATIVE in decided and POSITIVE not in decided
    actual = {target_path(entry) for entry in read_json(scope / "targets.json")[1]}
    assert actual == {POSITIVE}
    records, checked = verify_staged_semgrep(stages, repo)
    assert checked == anchor
    assert {(r["check_id"], r["path"]) for r in records} == {
        (PYTHON_RULE, POSITIVE), ("workflow21-marker", "tracked.py"),
    }
    # Check the complete native finding, including message/metadata, position and multiplicity.
    retained = [r for r in records if r["check_id"] == PYTHON_RULE]
    assert len(retained) == 1 and retained == read_json(scope / "scan.json")["results"]
    checked_manifest = read_json(evidence / "remediation-manifest.json")["static_capture"]["semgrep"]
    assert checked_manifest["finding_count"] == 2
    assert checked_manifest["material_count"] == receipt["counts"]["semgrep_material"]
    assert set(receipt["captures"]["semgrep"]) == {"bytes", "sha256", "exit_code"}
    assert receipt["captures"]["semgrep"]["sha256"] == anchor
    assert receipt["client_delivery_allowed"] is False
    public = json.dumps(receipt)
    for private_value in (POSITIVE, NEGATIVE, PYTHON_RULE, "private compiler transcript", "observation(consumer)"):
        assert private_value not in public


def change_json(path, edit):
    value = read_json(path)
    edit(value)
    write_json(path, value)


def mutate(stages, damage):
    full = stages / "full"
    taint = named_stage(stages, PYTHON_RULE)
    decisions = stages / "decisions.json"
    if damage == "missing-generated-target":
        def remove_generated(plan):
            plan[1][:] = [entry for entry in plan[1] if target_path(entry) != NEGATIVE]
        change_json(full / "targets.json", remove_generated)
    elif damage == "incomplete-ordinary-stage":
        # Both the ordinary marker and the staged rule select this Python file.
        # Dropping it in the ordinary stage must not be covered by the taint stage.
        shared = stages / "stages/rest"
        def remove_control(plan):
            plan[1][:] = [entry for entry in plan[1] if target_path(entry) != NEGATIVE]
        for name in ("targets.json", "confirm-targets.json"):
            change_json(shared / name, remove_control)
        change_json(shared / "scan.json", lambda data: data["paths"]["scanned"].remove(NEGATIVE))
    elif damage == "missing-stage":
        shutil.rmtree(taint)
    elif damage == "changed-rule":
        change_json(taint / "rules.json", lambda data: data["rules"][0].update(message="changed"))
    elif damage == "omitted-candidate":
        # Invent a negative using a real proof taken from a different target.
        def forge_exclusion(data):
            data[PYTHON_RULE][POSITIVE] = data[PYTHON_RULE][NEGATIVE]
        change_json(decisions, forge_exclusion)
    elif damage == "missing-candidate-capture":
        change_json(taint / "scan.json", lambda data: data["paths"]["scanned"].remove(POSITIVE))
    elif damage == "duplicate-coverage":
        change_json(full / "targets.json", lambda data: data[1].append(data[1][0]))
    elif damage == "malformed-capture":
        (taint / "scan.json").write_bytes(b'{"results": [')
    elif damage == "zero-exit-timeout":
        assert read_json(taint / "exit.json")["scan"] == 0
        def add_timeout(data):
            data["time"]["fixpoint_timeouts"] = [{"error_type": "Fixpoint timeout", "severity": "warn"}]
        change_json(taint / "scan.json", add_timeout)
    elif damage == "scan-error":
        change_json(taint / "scan.json", lambda data: data["errors"].append({"type": "PartialParsing"}))
    elif damage == "skipped-rule":
        change_json(taint / "scan.json", lambda data: data.update(skipped_rules=[{"rule_id": PYTHON_RULE}]))
    elif damage == "malformed-finding":
        change_json(taint / "scan.json", lambda data: data["results"][0].update(start=None))
    else:
        raise AssertionError(damage)


@pytest.mark.parametrize("damage", [
    "missing-generated-target", "incomplete-ordinary-stage", "missing-stage", "changed-rule", "omitted-candidate",
    "missing-candidate-capture", "duplicate-coverage", "malformed-capture", "zero-exit-timeout", "scan-error",
    "skipped-rule", "malformed-finding",
])
def test_invalid_stages_never_issue_receipt(collected, tmp_path, monkeypatch, damage):
    from scripts.verify_staged_semgrep import bundle_commitment, verify_staged_semgrep

    repo, evidence, stages, _, identity, _ = collected
    damaged = tmp_path / "damaged"
    shutil.copytree(stages, damaged)
    mutate(damaged, damage)
    # Rebind the outer digest intentionally: each semantic fault must still reject
    # if its damaged bytes had been sealed by the collector itself.
    sealed = bundle_commitment(damaged)
    monkeypatch.setenv("NICO_SEMGREP_CAPTURE_SHA256", sealed)
    with pytest.raises(ValueError):
        verify_staged_semgrep(damaged, repo)
    with pytest.raises(ValueError):
        build_receipt(evidence, repo, damaged, sealed, identity)


@pytest.mark.parametrize("path", [POSITIVE, NEGATIVE])
def test_changed_generated_bytes_rejected(collected, path):
    repo, evidence, stages, anchor, identity, _ = collected
    actual = repo / path
    before = actual.read_bytes()
    try:
        actual.write_bytes(before + b"\n# generated bytes changed\n")
        with pytest.raises(ValueError):
            build_receipt(evidence, repo, stages, anchor, identity)
    finally:
        actual.write_bytes(before)


def test_tampered_native_finding_rejected_by_external_seal(collected, tmp_path):
    repo, evidence, stages, anchor, identity, _ = collected
    damaged = tmp_path / "damaged"
    shutil.copytree(stages, damaged)
    capture = named_stage(damaged, PYTHON_RULE) / "scan.json"
    change_json(capture, lambda data: data["results"][0]["extra"].update(message="forged"))
    with pytest.raises(ValueError):
        build_receipt(evidence, repo, damaged, anchor, identity)


def test_stale_run_and_unsealed_capture_rejected(collected, monkeypatch):
    repo, evidence, stages, anchor, identity, _ = collected
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    with pytest.raises(ValueError):
        build_receipt(evidence, repo, stages, anchor, dict(identity, attempt="2"))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.delenv("NICO_SEMGREP_CAPTURE_SHA256")
    with pytest.raises(ValueError):
        build_receipt(evidence, repo, stages, anchor, identity)


def test_staged_manifest_cannot_downgrade_or_change_material_count(collected, tmp_path):
    repo, evidence, stages, anchor, identity, _ = collected
    broken = tmp_path / "evidence"
    shutil.copytree(evidence, broken)
    manifest = broken / "remediation-manifest.json"
    change_json(manifest, lambda data: data["static_capture"]["semgrep"].pop("mode"))
    with pytest.raises(ValueError):
        build_receipt(broken, repo, stages, anchor, identity)
    shutil.copy(evidence / manifest.name, manifest)
    change_json(manifest, lambda data: data["summary"].update(semgrep_material=100))
    with pytest.raises(ValueError):
        build_receipt(broken, repo, stages, anchor, identity)


def test_unreviewed_rule_revision_runs_on_ordinary_scope(collected, tmp_path, monkeypatch):
    from scripts.collect_staged_semgrep import collect
    from scripts.verify_staged_semgrep import verify_staged_semgrep

    repo, _, stages, _, _, _ = collected
    rules = read_json(stages / "full/rules.json")
    original, = (r for r in rules["rules"] if r["id"] == PYTHON_RULE)
    original["message"] = "New registry definition requiring ordinary execution"
    config = tmp_path / "revised.json"
    write_json(config, rules)
    alternate = tmp_path / "captures"
    seal = collect(repo, Path(shutil.which("semgrep")), str(config), alternate)
    monkeypatch.setenv("NICO_SEMGREP_CAPTURE_SHA256", seal)
    records, _ = verify_staged_semgrep(alternate, repo)
    header = read_json(alternate / "manifest.json")
    ordinary, = (s for s in header["stages"] if s["name"] == "rest")
    assert PYTHON_RULE in ordinary["rule_ids"]
    assert PYTHON_RULE not in read_json(alternate / "decisions.json")
    assert any(r["check_id"] == PYTHON_RULE and r["path"] == POSITIVE for r in records)


def test_native_finding_multiplicity_is_preserved(collected, tmp_path, monkeypatch):
    from scripts.verify_staged_semgrep import bundle_commitment, verify_staged_semgrep

    repo, _, stages, _, _, _ = collected
    doubled = tmp_path / "multiplicity"
    shutil.copytree(stages, doubled)
    capture = named_stage(doubled, PYTHON_RULE) / "scan.json"
    row, = read_json(capture)["results"]
    change_json(capture, lambda data: data["results"].append(row))
    monkeypatch.setenv("NICO_SEMGREP_CAPTURE_SHA256", bundle_commitment(doubled))
    findings, _ = verify_staged_semgrep(doubled, repo)
    assert findings.count(row) == 2


def test_python_exclusion_requires_reviewed_definition_and_decodable_source(collected, tmp_path, monkeypatch):
    from scripts.staged_semgrep_predicates import RULE_HASHES, exclusion_reason
    from scripts.verify_staged_semgrep import _native_core

    repo, _, stages, _, _, _ = collected
    core = _native_core(repo, read_json(stages / "manifest.json")["core_sha256"])
    target = tmp_path / "guard.py"
    options = {"core": core, "target_path": target}

    rule = fixture_rule()
    encoded = json.dumps(rule, sort_keys=True, separators=(",", ":")).encode()
    monkeypatch.setitem(RULE_HASHES, PYTHON_RULE, hashlib.sha256(encoded).hexdigest())
    clean = b"def f(x):\n    return x\n"
    target.write_bytes(clean)
    assert exclusion_reason(rule, "1.185.0", clean, "python") is None
    assert exclusion_reason(rule, "1.185.0", clean, "python", **options) == "python-credential-keyword-absent"
    assert exclusion_reason(rule, "1.187.0", clean, "python", **options) is None
    assert exclusion_reason(dict(rule, severity="WARNING"), "1.185.0", clean, "python", **options) is None
    assert exclusion_reason(rule, "1.185.0", clean, "typescript", **options) is None
    for uncertain in (
        b"def f(:\n", b"# coding: unrecognized-fixture-codec\n", b"\xff\n",
        b"consumer(aws_session_token='test')", b"consumer(aws_secret_access_key_suffix='test')",
        "consumer(ａｗｓ_session_token='test')".encode("utf-8"),
    ):
        target.write_bytes(uncertain)
        assert exclusion_reason(rule, "1.185.0", uncertain, "python", **options) is None


def test_path_constrained_ordinary_rule_keeps_native_scope(collected, tmp_path, monkeypatch):
    from scripts.collect_staged_semgrep import collect
    from scripts.verify_staged_semgrep import verify_staged_semgrep

    repo, _, stages, _, _, _ = collected
    rules = read_json(stages / "full/rules.json")
    ordinary, = (r for r in rules["rules"] if r["id"] == "workflow21-marker")
    ordinary["paths"] = {"include": ["tracked.py"]}
    config = tmp_path / "path-rule.json"
    write_json(config, rules)
    restricted = tmp_path / "restricted"
    seal = collect(repo, Path(shutil.which("semgrep")), str(config), restricted)
    monkeypatch.setenv("NICO_SEMGREP_CAPTURE_SHA256", seal)
    findings, checked = verify_staged_semgrep(restricted, repo)
    assert checked == seal
    assert {(r["check_id"], r["path"]) for r in findings} == {
        (PYTHON_RULE, POSITIVE), ("workflow21-marker", "tracked.py"),
    }
    ordinary_targets = read_json(restricted / "stages/rest/targets.json")[1]
    assert [target_path(row) for row in ordinary_targets] == ["tracked.py"]


def test_native_javascript_exclusions_keep_uncertain_syntax(collected, tmp_path, monkeypatch):
    from scripts import staged_semgrep_predicates as predicates
    from scripts.verify_staged_semgrep import _native_core

    repo, _, stages, _, _, _ = collected
    digest = read_json(stages / "manifest.json")["core_sha256"]
    core = _native_core(repo, digest)
    if digest != predicates._CORE_HASH or core is None:
        pytest.skip("native JavaScript exclusions require the reviewed Linux CE 1.185.0 core")
    registry = os.environ.get("NICO_TEST_FROZEN_RULES")
    if registry:
        lookup = {r["id"]: r for r in read_json(Path(registry))["rules"]}
        rules = [lookup[key] for key in (predicates.REACT_RULE, predicates.BROWSER_RULE)]
    else:
        # Only the test process recognizes these synthetic rule bodies; production uses
        # the two complete reviewed rule definitions and their pinned content hashes.
        rules = [{"id": key} for key in (predicates.REACT_RULE, predicates.BROWSER_RULE)]
        for rule in rules:
            encoded = json.dumps(rule, sort_keys=True, separators=(",", ":")).encode()
            monkeypatch.setitem(predicates.RULE_HASHES, rule["id"], hashlib.sha256(encoded).hexdigest())
    cases = [
        (r"function f(p) { document.wr\u0069te(p.name); }", (False, False)),
        ("function f(p) { document.write(p.name); }", (False, True)),
        ('import {write as f} from "document"; function g(p) { f(p.name); }', (False, True)),
        ('import {writeThing} from "./model"; function f(p) { writeThing(p.name); }', (True, True)),
        ("for (let i=0; i<2; i += 1) {}", (True, True)),
        ('function f(p) { p["<tag"] += 1; }', (True, False)),
        ("function bad( {", (False, False)),
    ]
    for n, (source, expected) in enumerate(cases):
        target = tmp_path / f"input{n}.ts"
        target.write_text(source)
        excluded = tuple(bool(predicates.exclusion_reason(rule, "1.185.0", target.read_bytes(), "ts",
                                                           core=core, target_path=target)) for rule in rules)
        assert excluded == expected, n
