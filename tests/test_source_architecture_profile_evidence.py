"""Actual collector/provider contract for bounded source architecture and coverage."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from tests.test_snapshot_repository_evidence import git_profile

from nico import snapshot_repository_evidence as snapshot_collector
from nico import hosted_provider_comprehensive_runtime_v1 as hosted_collector
from nico.comprehensive_native_providers import (
    architecture_data_flow_provider,
    deployment_review_provider,
)

SHA = "a" * 40
FILES = {
    "app.py": "import requests\nimport sqlite3\nimport subprocess\n\ndef work():\n    requests.get('https://example.invalid')\n    sqlite3.connect('local.db')\n    subprocess.run(['worker'])\n",
    "client.ts": "import client from './client';\nfetch('/api/items');\n// fetch('/not-executed');\n",
    "Dockerfile": "FROM python:3.12\nEXPOSE 8080\nUSER worker\nCMD [\"python\", \"app.py\"]\n",
    "vercel.json": '{"buildCommand":"npm run build"}',
    "package.json": '{"dependencies":{"example-package":"1.0.0"}}',
    "README.md": "# Repository\n",
}


class Store:
    def __init__(self):
        self.data = {}

    def get(self, collection, key):
        return self.data.get((collection, key))

    def put(self, collection, key, value):
        self.data[(collection, key)] = value
        return value

    def audit(self, *args, **kwargs):
        pass


class SnapshotClient:
    access_mode = "authenticated_read_only"
    credential_used = True
    headers = {}

    def __init__(self, files, *, truncated=False, missing=()):
        self.files = files
        self.truncated = truncated
        self.missing = set(missing)

    def repo_url(self, repository, path=""):
        return "https://api.github.test/repos/owner/repository" + path

    def get_json(self, url, params=None):
        path = url.split("/repos/owner/repository", 1)[-1]
        if path.startswith("/git/trees/"):
            profile = git_profile(self.files)
            return {"sha": profile["tree_sha"], "truncated": self.truncated,
                    "tree": [dict(row, path=p) for p, row in profile["raw_blob_inventory"].items()]}, None
        if path == "/contents":
            return [{"name": p} for p in self.files], None
        if path.startswith("/contents/"):
            name = unquote(path.removeprefix("/contents/"))
            if name in self.missing:
                return None, "404"
            value = self.files.get(name)
            if value is not None:
                return {"type": "file", "size": len(value.encode()),
                        "content": base64.b64encode(value.encode()).decode()}, None
        if path == "/deployments":
            return [], None
        return None, "404"

    def get_commits(self, *args):
        return [], None

    def get_pulls(self, *args):
        return [], None

    def get_workflow_runs(self, *args):
        return [], None


def identities():
    context = {"run_id": "run_source_observation", "repository": "owner/repository",
               "commit_sha": SHA, "customer_id": "customer_test",
               "project_id": "project_test", "evidence_ledger_id": "ledger_test"}
    snapshot = {**context, "status": "attached", "snapshot_id": "snapshot_test",
                "tree_sha": "b" * 40, "captured_at": "2026-09-08T10:00:00Z"}
    return context, snapshot


def collect(kind, monkeypatch, tmp_path, files=None, *, truncated=False, missing=()):
    # This fixture controls the bounded API/checkout input. The production
    # archive extension has its own real-collector tests with retained ZIPs.
    from nico import full_source_archive_profile_v1 as archive
    def unavailable_archive(*args, **kwargs):
        raise OSError("archive is outside this bounded fixture")
    monkeypatch.setattr(archive, "_download_archive", unavailable_archive)
    files = dict(FILES if files is None else files)
    context, snapshot = identities()
    store = Store()
    if kind == "snapshot":
        snapshot.update(provider="github", exact_commit_verified=True, tree_sha=git_profile(files)["tree_sha"])
        repository, complexity = snapshot_collector.collect_snapshot_repository_evidence(
            context, snapshot, store=store,
            client=SnapshotClient(files, truncated=truncated, missing=missing))
    else:
        # Commit first, then let the production reader inspect HEAD and the actual checkout.
        checkout = Path(mkdtemp(dir=tmp_path))
        env = dict(PATH=os.environ["PATH"], HOME=str(tmp_path), GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_DATE="2026-09-08T10:00:00Z", GIT_COMMITTER_DATE="2026-09-08T10:00:00Z")

        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                            "user.email=fixture@example.invalid", *args],
                                           cwd=checkout, env=env, text=True).strip()

        git("init", "-q", "--object-format=sha1")
        for path, value in files.items():
            target = checkout / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value.encode())
            target.chmod(0o644)
        git("add", "--all")
        git("commit", "-qm", "Fixture", "--allow-empty")
        revision = git("rev-parse", "HEAD")
        assert git("rev-parse", "HEAD^{tree}") == git_profile(files)["tree_sha"]
        for path in missing:
            (checkout / path).unlink()
        provider = "gitlab" if kind == "hosted" else kind
        host = {"gitlab": "gitlab.com", "bitbucket_cloud": "bitbucket.org", "azure_devops": "dev.azure.com"}[provider]
        manifest = json.dumps([provider, "42", revision, sorted(files)]).encode()
        fingerprint = "sha256:" + hashlib.sha256(manifest).hexdigest()
        context.update(commit_sha=revision, repository_provider=provider)
        snapshot.update(provider=provider, commit_sha=revision, exact_commit_verified=True,
                        provider_instance="https://" + host, provider_repository_id="42",
                        tree_identity_type="provider_snapshot_manifest_sha256", tree_sha=fingerprint,
                        provider_source_fingerprint=fingerprint, access_mode="authenticated_read_only",
                        credential_used=True)
        monkeypatch.setattr(hosted_collector, "checkout_hosted_provider_snapshot",
                            lambda *args, **kwargs: (checkout, revision, []))
        monkeypatch.setattr(hosted_collector, "_load_collection", lambda *args: {})
        envelope = SimpleNamespace(collection_limitations=(), ci_runs=(), ci_jobs=(),
                                   access=SimpleNamespace(read_only=True),
                                   snapshot=SimpleNamespace(revision=revision, source_fingerprint=fingerprint),
                                   identity=SimpleNamespace(repository_id="42"),
                                   deployments=(), change_requests=(), exact_source_locators=(),
                                   capability_status=())
        monkeypatch.setattr(hosted_collector, "_adapt_payload",
                            lambda *args: SimpleNamespace(envelope=envelope, warnings=()))
        repository, complexity = hosted_collector.collect_hosted_provider_repository_evidence(
            context, snapshot, store=store)
    context["prior_stage_results"] = {
        "immutable_repository_snapshot": {"snapshot": snapshot},
        "repository_and_delivery_evidence": {
            "repository_evidence": repository, "complexity_evidence": complexity}}
    from source_function_witness_fixture import bind_fixture_witness
    bind_fixture_witness(monkeypatch, tmp_path, context, repository, complexity)
    return context, repository, complexity, store


@pytest.mark.parametrize("kind", ["snapshot", "hosted"])
def test_actual_collectors_and_providers_use_source_bound_observations(kind, monkeypatch, tmp_path):
    context, repository, complexity, store = collect(kind, monkeypatch, tmp_path)
    observation = repository["architecture_evidence"]["source_observation"]
    assert observation["run_id"] == context["run_id"]
    assert observation["snapshot_id"] == "snapshot_test"
    assert observation["commit_sha"] == context["commit_sha"] == repository["snapshot_commit_sha"]
    assert observation["repository"] == context["repository"]
    assert observation["runtime_topology_verified"] is False
    assert any(row["kind"] == "http_call" for row in observation["interactions"])
    assert any(row["kind"] == "storage_call" for row in observation["interactions"])
    assert any(row["kind"] == "process_call" for row in observation["interactions"])
    assert any(row["kind"] == "import" and row["target"] == "./client" for row in observation["interactions"])
    assert all("retained_text_sha256" not in row for row in observation["input_inventory"])
    assert all(len(row["observed_text_sha256"]) == 64 for row in observation["input_inventory"])
    assert store.get("evidence_items", repository["evidence_id"])["evidence"]["architecture_evidence"] == repository["architecture_evidence"]
    architecture = architecture_data_flow_provider(context)
    deployment = deployment_review_provider(context)
    assert architecture["evidence"]["source_observation"] == observation
    assert architecture["evidence"]["runtime_topology_verified"] is False
    assert architecture["evidence"]["structured_tables"]
    assert deployment["evidence"]["declared_infrastructure"]
    assert deployment["evidence"]["runtime_topology_verified"] is False
    assert deployment["evidence"]["operational_history_is_runtime_topology_proof"] is False
    assert complexity["profile_coverage"]["inventory_complete"] is True
    assert complexity["profile_coverage"]["analyzed_source_files"] <= complexity["profile_coverage"]["sampled_eligible_source_files"]


@pytest.mark.parametrize("kind", ["snapshot", "hosted", "bitbucket_cloud", "azure_devops"])
def test_nested_source_keeps_exact_observation_identity(kind, monkeypatch, tmp_path):
    monkeypatch.setenv("NICO_ALLOW_PROJECT_COMMANDS", "false")
    path = "services/custom/handler.py"
    source = "import sqlite3\nsqlite3.connect('local.db')\n"
    context, repository, complexity, store = collect(
        kind, monkeypatch, tmp_path, files={path: source, "README.md": "# fixture"})
    observation = repository["architecture_evidence"]["source_observation"]
    assert observation["run_id"] == context["run_id"]
    assert observation["snapshot_id"] == "snapshot_test"
    assert observation["commit_sha"] == context["commit_sha"] == repository["snapshot_commit_sha"]
    assert observation["repository"] == context["repository"]
    assert any(row["observed_text_sha256"] == hashlib.sha256(source.encode()).hexdigest()
               for row in observation["input_inventory"])
    assert observation["runtime_topology_verified"] is False
    coverage = complexity["profile_coverage"]
    from nico.source_acquisition_truth import reuse
    snapshot = context["prior_stage_results"]["immutable_repository_snapshot"]["snapshot"]
    pair = [store.get("evidence_items", row["evidence_id"]) for row in (repository, complexity)]
    cached, paired = reuse(context, snapshot, *pair)
    assert cached["source_acquisition_v1"] == paired["source_acquisition_v1"] == repository["source_acquisition_v1"]
    assert cached["required_source_evidence_complete"] is True
    if kind != "snapshot":
        assert cached["source_acquisition_v1"]["git_tree"] != snapshot["provider_source_fingerprint"]
    assert repository["source_acquisition_v1"] == complexity["source_acquisition_v1"]
    assert repository["required_source_evidence_complete"] is True
    assert repository["execution_input_manifest"]["members"][path]["sha256"] == hashlib.sha256(source.encode()).hexdigest()
    assert coverage["eligible_source_files"] == 1
    assert coverage["sampled_eligible_source_files"] == 1
    assert coverage["analyzed_source_files"] == 1
    assert coverage["unsampled_eligible_source_files"] == 0
    assert coverage["absence_of_findings_proven"] is False
    assert store.get("evidence_items", repository["evidence_id"])["evidence"]["architecture_evidence"] == repository["architecture_evidence"]
    assert architecture_data_flow_provider(context)["evidence"]["source_observation"] == observation


def assert_rejected_observation_tables(result, provider):
    """Rejected source cannot populate observations or measured policy results."""
    evidence = result["evidence"]
    assert not evidence.get("source_observation")
    if provider is deployment_review_provider:
        assert not evidence.get("structured_tables")
        return
    profile = evidence["architecture_policy_conformance_v1"]
    assert profile["status"] == "incomplete"
    assert profile["counts"] == {"pass": 0, "fail": 0, "unknown": 2, "not_applicable": 0}
    assert profile["normative_denominator"] == 2
    assert profile["conformance_percentage"] is None
    assert profile["critical_status"] == "unknown"
    for rule in profile["rules"]:
        assert rule["status"] == "unknown"
        assert rule["reason"] == "qualified_source_evidence_required"
        for field in ("violations", "observed_violations", "measured_functions", "total_functions"):
            assert rule[field] is None
    tables = evidence["structured_tables"]
    assert [table["title"] for table in tables] == [
        "Architecture policy conformance — function maintainability", "Architecture policy rules"]
    summary = dict(tables[0]["rows"])
    assert summary["Policy status"] == "Policy incomplete"
    assert summary["Policy conformance percentage"] == "No qualified percentage"
    assert all(row[1] == "Policy unknown" and row[3:5] == [None, None]
               for row in tables[1]["rows"])


@pytest.mark.parametrize("damage", ["run_id", "repository", "commit_sha", "snapshot_id", "observation_sha256", "input_hash"])
def test_real_provider_rejects_wrong_identity_and_corrupt_observations(damage, monkeypatch, tmp_path):
    context, repository, _, _ = collect("snapshot", monkeypatch, tmp_path)
    observation = repository["architecture_evidence"]["source_observation"]
    if damage == "input_hash":
        observation["input_inventory"][0]["observed_text_sha256"] = "f" * 64
    else:
        observation[damage] = "wrong"
    for provider in (architecture_data_flow_provider, deployment_review_provider):
        result = provider(context)
        assert result["evidence"]["source_observation_status"] == "unavailable"
        assert not result["evidence"].get("source_observation")
        assert_rejected_observation_tables(result, provider)
        assert result["unavailable_data_notes"]


@pytest.mark.parametrize("kind", ["hosted", "bitbucket_cloud", "azure_devops"])
def test_missing_checkout_member_stays_eligible(kind, monkeypatch, tmp_path):
    _, repo, comp, _ = collect(kind, monkeypatch, tmp_path,
                               {"app.py": "a = 1", "other.py": "b = 2"}, missing=("other.py",))
    assert comp["profile_coverage"]["eligible_source_files"] == 2
    assert set(repo["execution_input_manifest"]["members"]) == {"app.py"}
    assert repo["source_acquisition_v1"]["state"] == "incomplete"
    assert repo["required_source_evidence_complete"] is False


def test_incomplete_inventory_and_unreadable_named_source_cannot_claim_whole_coverage(monkeypatch, tmp_path):
    context, repository, complexity, _ = collect(
        "snapshot", monkeypatch, tmp_path, truncated=True, missing=("app.py",))
    coverage = complexity["profile_coverage"]
    assert coverage["inventory_complete"] is False
    assert coverage["whole_repository_coverage_percent"] is None
    assert coverage["coverage_denominator_scope"] == "observed_paths_only"
    assert "app.py" in coverage["unavailable_paths"]
    assert any("app.py" in note for note in repository["unavailable_data_notes"])


@pytest.mark.parametrize("kind", ["snapshot", "hosted"])
def test_reordered_inputs_preserve_observation_and_sampling(kind, monkeypatch, tmp_path):
    first = collect(kind, monkeypatch, tmp_path, FILES)[1:]
    second = collect(kind, monkeypatch, tmp_path, dict(reversed(list(FILES.items()))))[1:]
    assert first[0]["architecture_evidence"]["source_observation"] == second[0]["architecture_evidence"]["source_observation"]
    assert first[1]["profile_coverage"] == second[1]["profile_coverage"]


def test_observation_does_not_invent_edges_from_comments_or_directory_names(monkeypatch, tmp_path):
    files = {"app.py": "# requests.get('fake')\ntext = 'sqlite3.connect(fake)'\n",
             "web.ts": "// fetch('/fake')\nconst text = 'fetch(fake)';\nconst regex = /fetch(fake)/;\n",
             "database/README.md": "# This directory is not deployment evidence\n"}
    _, repository, _, _ = collect("snapshot", monkeypatch, tmp_path, files)
    observation = repository["architecture_evidence"]["source_observation"]
    assert observation["interactions"] == []
    assert observation["declared_infrastructure"] == []
    assert observation["unknowns"]


def test_profile_keeps_budgets_parser_failures_and_honest_sampling(monkeypatch, tmp_path):
    files = {f"source_{i:03}.py": "def f():\n    return 1\n" for i in range(100)}
    files["source_000.py"] = "def broken(:\n"
    files["oversized.py"] = "#" * 240_001
    files["tests/test_excluded.py"] = "def test_f():\n    pass\n"
    _, _, complexity, _ = collect("snapshot", monkeypatch, tmp_path, files)
    coverage = complexity["profile_coverage"]
    assert coverage["file_limit"] == 90
    assert coverage["per_file_byte_limit"] == 240_000
    assert coverage["profiled_text_files"] <= 90
    assert coverage["analyzed_source_files"] == complexity["files_analyzed"]
    assert coverage["whole_repository_coverage_percent"] < 100
    assert coverage["unsampled_eligible_source_files"] > 0
    assert "oversized.py" in coverage["size_excluded_paths"]
    assert "tests/test_excluded.py" in coverage["complexity_excluded_paths"]
    assert any("source_000.py" in note for note in coverage["parser_notes"])


def test_coverage_refuses_foreign_or_overcounted_analysis():
    from nico.repository_profile_coverage_v1 import profile_coverage
    profile = {"tree_paths": ["app.py"], "files": {"foreign.py": "x = 1"},
               "tree_collection_succeeded": True, "tree_truncated": False,
               "unavailable": []}
    with pytest.raises(ValueError, match="profile_sample_outside_inventory"):
        profile_coverage(profile, {"files_analyzed": 1, "parse_notes": []})
    profile["files"] = {"app.py": "x = 1"}
    with pytest.raises(ValueError, match="profile_analyzed_exceeds_sample"):
        profile_coverage(profile, {"files_analyzed": 2, "parse_notes": []})


def test_snapshot_profile_enforces_actual_observed_byte_limit():
    client = SnapshotClient({"app.py": "x" * 240_001})
    original = client.get_json

    def false_size(url, params=None):
        payload, error = original(url, params)
        if isinstance(payload, dict) and payload.get("type") == "file":
            payload["size"] = 10
        return payload, error

    client.get_json = false_size
    text, error = snapshot_collector._text_file(client, "owner/repository", "app.py", SHA)
    assert text is None
    assert "limit" in error


def test_hosted_profile_does_not_follow_symlink_source(tmp_path):
    (tmp_path / "app.py").symlink_to(tmp_path / "absent.py")
    profile = hosted_collector._profile_checkout(tmp_path)
    assert profile["files"] == {}
    assert "app.py" in profile["unavailable_paths"]
    assert "app.py" in profile["tree_paths"]


def test_excluded_source_cannot_satisfy_whole_source_coverage(monkeypatch, tmp_path):
    _, _, complexity, _ = collect("snapshot", monkeypatch, tmp_path, {
        "app.py": "x = 1\n", "tests/test_app.py": "def test_app():\n    pass\n"})
    coverage = complexity["profile_coverage"]
    assert coverage["eligible_source_coverage_percent"] == 100
    assert coverage["whole_repository_coverage_percent"] == 50
    assert coverage["complexity_excluded_source_files"] == 1


@pytest.mark.parametrize("path,source", [
    ("app.ts", "interface LocalCache { fetch(key: string): string; }"),
    ("app.js", "const cache={fetch(key){return key;}}; cache.fetch('local');"),
    ("app.py", "import requests\ndef local_read(requests):\n    return requests.get('key')\n"),
    ("app.js", "const fetch = localRead; fetch('key');"),
    ("app.js", "const {fetch} = localCache; fetch('key');"),
    ("app.js", "import {fetch} from './local'; fetch('key');"),
    ("app.js", "function localRead(cache) { return cache . /* local */ fetch('local'); }"),
])
def test_source_identifiers_do_not_invent_network_edges(path, source, monkeypatch, tmp_path):
    context, _, _, _ = collect("snapshot", monkeypatch, tmp_path, {path: source})
    observed = architecture_data_flow_provider(context)["evidence"]["source_observation"]
    assert not [row for row in observed["interactions"] if row["kind"] == "http_call"]


@pytest.mark.parametrize("damage", ["component_path", "component_id", "interaction_source", "evidence_none", "line_string", "line_outside_source"])
def test_self_consistent_corrupt_row_metadata_is_rejected(damage, monkeypatch, tmp_path):
    context, repository, _, _ = collect("snapshot", monkeypatch, tmp_path)
    observed = repository["architecture_evidence"]["source_observation"]
    if damage == "component_path":
        observed["components"][0]["path"] = "never-collected.py"
    elif damage == "component_id":
        observed["components"][0]["id"] = "never-collected.py"
    elif damage == "interaction_source":
        observed["interactions"][0]["source"] = "never-collected.py"
    elif damage == "evidence_none":
        observed["components"][0]["evidence"] = None
    elif damage == "line_string":
        observed["interactions"][0]["evidence"]["line"] = "line one"
    else:
        observed["interactions"][0]["evidence"]["line"] = 999999
    payload = {key: value for key, value in observed.items() if key != "observation_sha256"}
    observed["observation_sha256"] = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    for provider in (architecture_data_flow_provider, deployment_review_provider):
        result = provider(context)
        assert result["evidence"]["source_observation_status"] == "unavailable"
        assert_rejected_observation_tables(result, provider)


def test_hosted_inventory_keeps_safe_unavailable_directory_name(monkeypatch, tmp_path):
    def incomplete_walk(root, *, onerror, followlinks):
        onerror(PermissionError(13, "denied", str(tmp_path / "unreadable-source")))
        onerror(PermissionError(13, "denied", "/outside-private-location"))
        return iter(())
    monkeypatch.setattr("os.walk", incomplete_walk)
    profile = hosted_collector._profile_checkout(tmp_path)
    assert profile["tree_collection_succeeded"] is False
    assert profile["unavailable_paths"] == ["unreadable-source"]
    assert any("unreadable-source" in note for note in profile["unavailable"])
    assert "outside-private-location" not in str(profile)


def test_legitimate_bare_fetch_inside_assignment_remains_observed(monkeypatch, tmp_path):
    context, _, _, _ = collect("snapshot", monkeypatch, tmp_path, {
        "app.js": "async function run() { const response = await fetch('/api'); return response; }"})
    observed = architecture_data_flow_provider(context)["evidence"]["source_observation"]
    assert [(row["kind"], row["target"]) for row in observed["interactions"]] == [("http_call", "fetch")]
