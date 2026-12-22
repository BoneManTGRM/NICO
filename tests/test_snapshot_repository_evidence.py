from __future__ import annotations

import base64
import json
from copy import deepcopy
from datetime import datetime, timezone
from urllib.parse import unquote
from uuid import uuid4

import pytest

from nico.snapshot_repository_evidence import (
    _public_git_profile,
    _workflows,
    collect_snapshot_repository_evidence,
)
from nico.snapshot_execution_inputs import raw_input_record, execution_input_manifest
from nico.source_acquisition_truth import KEY, _root, _binding, _projection, reuse


def git_profile(files):
    raw = {path: raw_input_record(text if isinstance(text, bytes) else text.encode()) for path, text in files.items()}
    entries = {path: dict(type="blob", mode="100644", sha=r["blob_sha"], size=r["bytes"])
               for path, r in raw.items()}
    return dict(files=files, tree_paths=sorted(files), tree_sha=_root(entries),
                root_items=sorted({path.split("/")[0] for path in files}),
                raw_input_records=raw, raw_blob_inventory=entries, unavailable=[],
                tree_truncated=False, tree_collection_succeeded=True)


def report_coverage(identity, files, analyzed, *, sampled=None):
    """Build the actual stage projection, keeping acquisition separate from analysis."""
    from nico.repository_profile_coverage_v1 import profile_coverage
    from nico.snapshot_repository_evidence import _exact_source_identity

    profile = git_profile(files)
    if sampled is not None:
        profile["files"] = {p: files[p] for p in sampled}
        profile["raw_input_records"] = {p: profile["raw_input_records"][p] for p in sampled}
    coverage = profile_coverage(profile, dict(files_analyzed=len(analyzed), analyzed_source_paths=analyzed))
    tree = profile["tree_sha"]
    manifest = execution_input_manifest(profile, dict(identity, tree_sha=tree))
    fingerprint, _ = _exact_source_identity(identity["repository"], identity["commit_sha"],
                                             tree, list(files), list(profile["files"]))
    binding = _binding(dict(provider="github", repository=identity["repository"], run_id=identity["run_id"],
                            snapshot_commit_sha=identity["commit_sha"], snapshot_tree_sha=tree,
                            fingerprint=fingerprint), "credential_free_exact_sha_git", manifest, coverage)
    coverage[KEY] = binding["state"]
    coverage["acquisition_identity"] = _projection(binding)
    return coverage


class FakeSnapshotClient:
    def __init__(
        self,
        *,
        credential_used: bool = False,
        tree_truncated: bool = False,
        pull_error: str | None = None,
        tree_error: str | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict | None]] = []
        self.commit_sha = "a" * 40
        self.credential_used = credential_used
        self.access_mode = (
            "authenticated_read_only"
            if credential_used
            else "anonymous_public"
        )
        self.headers = (
            {"Authorization": "Bearer sentinel-provider-secret"}
            if credential_used
            else {}
        )
        self.tree_truncated = tree_truncated
        self.pull_error = pull_error
        self.tree_error = tree_error
        self.files = {
            "README.md": "# Snapshot project\n",
            "requirements.txt": "fastapi==0.115.0\n",
            "app.py": "def simple(value):\n    if value:\n        return 1\n    return 0\n",
            "service.py": "def calculate(a, b):\n    return a + b\n",
            "tests/test_app.py": "def test_simple():\n    assert True\n",
            ".github/workflows/ci.yml": "permissions: read-all\njobs:\n  test:\n    timeout-minutes: 10\n    steps:\n      - run: pytest\n",
        }

    @property
    def tree_sha(self):
        return git_profile(self.files)["tree_sha"]

    def repo_url(self, repository: str, path: str = "") -> str:
        if path.startswith("/zipball/"):
            raise OSError("Archives are outside this API fixture")
        return f"https://api.github.test/repos/{repository}{path}"

    def get_json(self, url: str, params: dict | None = None):
        self.calls.append((url, params))
        suffix = url.split("/repos/BoneManTGRM/NICO", 1)[-1]
        if suffix.startswith("/git/trees/"):
            if self.tree_error:
                return None, self.tree_error
            return {
                "sha": self.tree_sha,
                "truncated": self.tree_truncated,
                "tree": [dict(entry, path=path) for path, entry in
                         git_profile(self.files)["raw_blob_inventory"].items()],
            }, None
        if suffix == "/contents":
            return [{"name": "README.md"}, {"name": "app.py"}, {"name": "tests"}, {"name": ".github"}], None
        if suffix.startswith("/contents/"):
            path = unquote(suffix.removeprefix("/contents/"))
            content = self.files.get(path)
            if content is None:
                return None, "404"
            return {
                "type": "file",
                "size": len(content.encode()),
                "content": base64.b64encode(content.encode()).decode(),
            }, None
        if suffix == "/actions/runs/1/jobs":
            return {
                "jobs": [
                    {
                        "id": 11,
                        "name": "test",
                        "conclusion": "success",
                        "started_at": "2026-07-10T12:00:00Z",
                        "completed_at": "2026-07-10T12:02:00Z",
                        "runner_name": "hosted",
                    }
                ]
            }, None
        if suffix == "/deployments":
            return [], None
        return None, f"unexpected URL: {suffix}"

    def get_commits(self, repository: str, since_iso: str):
        return [
            {
                "sha": self.commit_sha,
                "commit": {"author": {"date": "2026-07-10T12:00:00Z"}, "message": "captured work"},
            },
            {
                "sha": "c" * 40,
                "commit": {"author": {"date": "2026-07-12T12:00:00Z"}, "message": "future work"},
            },
        ], None

    def get_pulls(self, repository: str, since: datetime):
        if self.pull_error:
            return [], self.pull_error
        return [
            {"number": 10, "state": "closed", "merged_at": "2026-07-10T13:00:00Z", "updated_at": "2026-07-10T13:00:00Z", "title": "captured PR"},
            {"number": 11, "state": "open", "merged_at": None, "updated_at": "2026-07-12T13:00:00Z", "title": "future PR"},
        ], None

    def get_workflow_runs(self, repository: str, since_iso: str):
        return [
            {
                "id": 1,
                "name": "CI",
                "head_sha": self.commit_sha,
                "created_at": "2026-07-10T12:00:00Z",
                "conclusion": "success",
            },
            {
                "id": 2,
                "name": "Future CI",
                "head_sha": "c" * 40,
                "created_at": "2026-07-12T12:00:00Z",
                "conclusion": "failure",
            },
        ], None


def test_workflows_reuse_exact_snapshot_files_before_api_reads() -> None:
    path = ".github/workflows/ci.yml"
    retained = {path: "permissions: read-all\njobs:\n  test:\n    steps:\n      - run: pytest\n"}
    client = FakeSnapshotClient(tree_error="GitHub returned 403: API rate limit exceeded")

    workflows, unavailable = _workflows(
        client,
        "BoneManTGRM/NICO",
        {"commit_sha": client.commit_sha},
        [path],
        retained,
    )

    assert workflows == retained
    assert unavailable == []
    assert client.calls == []


def _context() -> dict:
    suffix = uuid4().hex[:10]
    return {
        "run_id": f"midrun_evidence_{suffix}",
        "repository": "BoneManTGRM/NICO",
        "customer_id": f"customer_{suffix}",
        "project_id": f"project_{suffix}",
        "authorization_scope": "repository assessment only",
        "timeframe_days": 180,
    }


def _snapshot(context: dict) -> dict:
    return {
        "status": "attached",
        "snapshot_id": f"snapshot_{uuid4().hex[:10]}",
        "run_id": context["run_id"],
        "repository": context["repository"],
        "customer_id": context["customer_id"],
        "project_id": context["project_id"],
        "captured_at": "2026-07-11T20:00:00Z",
        "default_branch": "main",
        "commit_sha": "a" * 40,
        "tree_sha": FakeSnapshotClient().tree_sha,
        "provider": "github", "exact_commit_verified": True,
        "repository_visibility": "private",
        "repository_pushed_at": "2026-07-11T19:59:00Z",
    }


def test_code_evidence_uses_exact_commit_ref_and_retains_snapshot_identity():
    context = _context()
    snapshot = _snapshot(context)
    client = FakeSnapshotClient()
    snapshot_before = dict(snapshot)

    repository, complexity = collect_snapshot_repository_evidence(context, snapshot, client=client)

    assert repository["status"] == "attached"
    assert snapshot == snapshot_before
    assert repository["run_id"] == context["run_id"]
    assert repository["snapshot_id"] == snapshot["snapshot_id"]
    assert repository["snapshot_commit_sha"] == snapshot["commit_sha"]
    assert repository["repository_metadata"]["commit_sha"] == snapshot["commit_sha"]
    assert repository["file_evidence"]["snapshot_commit_sha"] == snapshot["commit_sha"]
    assert repository["dependency_evidence"]["snapshot_commit_sha"] == snapshot["commit_sha"]
    assert repository["workflow_evidence"]["workflow_configuration_snapshot_sha"] == snapshot["commit_sha"]
    assert repository["code_signal_evidence"]["snapshot_commit_sha"] == snapshot["commit_sha"]
    assert repository["repository_provider"] == "github"
    assert repository["repository_provider_instance"] == "github.com"
    assert repository["provider_access_observed"] is True
    assert repository["provider_access_binding_consistent"] is True
    assert repository["provider_access_mode"] == "anonymous_public"
    assert repository["provider_credential_used"] is False
    assert repository["required_source_evidence_complete"] is True
    assert repository["provider_pagination_complete"] is False
    assert repository["provider_source_fingerprint"].startswith("sha256:")
    assert len(repository["provider_source_fingerprint"]) == 71
    assert repository["assessment_snapshot_id"] == snapshot["snapshot_id"]
    assert repository["exact_source_locator_count"] == len(
        repository["exact_source_locators"]
    )
    assert repository["exact_source_locator_count"] == 6
    assert all(
        locator.startswith(
            f"https://github.com/BoneManTGRM/NICO/blob/{snapshot['commit_sha']}/"
        )
        and "?" not in locator
        and "#" not in locator
        for locator in repository["exact_source_locators"]
    )
    capability_states = {
        item["capability"]: item["state"]
        for item in repository["provider_capability_states"]
    }
    assert capability_states["repository"] == "supported"
    assert capability_states["tree"] == "supported"
    assert capability_states["source_links"] == "supported"
    assert any(
        "Link-header pagination proof was not retained" in note
        for note in repository["provider_collection_limitations"]
    )
    assert complexity["status"] == "attached"
    assert complexity["snapshot_commit_sha"] == snapshot["commit_sha"]
    assert complexity["run_id"] == context["run_id"]
    content_calls = [(url, params) for url, params in client.calls if "/contents" in url]
    assert content_calls
    assert all(params == {"ref": snapshot["commit_sha"]} for _, params in content_calls)
    tree_calls = [(url, params) for url, params in client.calls if "/git/trees/" in url]
    assert tree_calls == [(tree_calls[0][0], {"recursive": "1"})]
    assert snapshot["tree_sha"] in tree_calls[0][0]


def test_operational_history_is_bounded_to_capture_time_and_labeled_separately():
    context = _context()
    snapshot = _snapshot(context)
    repository, _ = collect_snapshot_repository_evidence(context, snapshot, client=FakeSnapshotClient())

    activity = repository["activity_evidence"]
    workflows = repository["workflow_evidence"]
    assert activity["status"] == "time_window_operational_evidence"
    assert activity["commits_returned"] == 1
    assert activity["pull_requests_returned"] == 1
    assert activity["sample_commits"][0]["sha"] == snapshot["commit_sha"][:12]
    assert activity["sample_pull_requests"][0]["number"] == 10
    assert workflows["workflow_run_count"] == 1
    assert workflows["successful_runs"] == 1
    assert workflows["non_success_runs"] == 0
    assert workflows["runs_matching_snapshot_sha"] == 1
    assert "historical operational evidence" in workflows["ci_runtime_guardrail"]
    assert "not exact-commit code evidence" in repository["operational_evidence_scope"]


def test_snapshot_workflow_configuration_and_job_evidence_are_distinct():
    context = _context()
    snapshot = _snapshot(context)
    repository, _ = collect_snapshot_repository_evidence(context, snapshot, client=FakeSnapshotClient())

    workflows = repository["workflow_evidence"]
    assert workflows["workflow_file_count"] == 1
    assert workflows["commands_detected"] == ["pytest"]
    assert workflows["explicit_permissions_present"] is True
    assert workflows["configuration_controls"]["timeout"] is True
    assert workflows["jobs_observed"] == 1
    assert workflows["successful_jobs"] == 1
    assert workflows["job_success_rate"] == 1.0


def test_snapshot_repository_evidence_is_idempotent_without_refetching():
    context = _context()
    snapshot = _snapshot(context)
    client = FakeSnapshotClient()

    first_repository, first_complexity = collect_snapshot_repository_evidence(context, snapshot, client=client)
    call_count = len(client.calls)
    second_repository, second_complexity = collect_snapshot_repository_evidence(context, snapshot, client=client)

    assert first_repository["evidence_id"] == second_repository["evidence_id"]
    assert first_complexity["evidence_id"] == second_complexity["evidence_id"]
    assert second_repository["idempotent_reuse"] is True
    assert "candidate_source_observations" not in first_repository
    assert "candidate_source_observations" not in second_repository
    assert second_complexity["idempotent_reuse"] is True
    assert len(client.calls) == call_count


def test_reuse_rejects_mixed_generations_and_stale_request():
    from nico.hosted_provider_comprehensive_runtime_v1 import _github_access_report_snapshot
    from tests.test_hosted_provider_comprehensive_runtime_v1 import MemoryStore

    context = _context()
    snapshot = _snapshot(context)
    store = MemoryStore()
    repo, comp = collect_snapshot_repository_evidence(context, snapshot, client=FakeSnapshotClient(), store=store)
    pair = [store.get("evidence_items", row["evidence_id"]) for row in (repo, comp)]
    assert repo[KEY] == comp[KEY] and repo[KEY]["state"] == "complete"
    assert reuse(context, snapshot, *pair)[0]["required_source_evidence_complete"] is True
    with pytest.raises(ValueError, match="source_acquisition_binding_mismatch"):
        reuse(dict(context, authorized_by="owner;expected_commit_sha=" + "c" * 40), snapshot, *pair)

    # The pre-execution-ID generation had membership but no origin receipt.
    prior = deepcopy(pair)
    for item in prior:
        del item["acquisition_execution_v1"]
    with pytest.raises(ValueError, match="source_acquisition_binding_mismatch"):
        reuse(context, snapshot, pair[0], prior[1])
    previous, _ = reuse(context, snapshot, *prior)
    assert previous["required_source_evidence_complete"] is False
    assert _github_access_report_snapshot(snapshot, previous) is not None

    # V22 GitHub already retained an execution manifest, without the paired stamps.
    legacy = deepcopy(prior)
    for envelope in legacy:
        row = envelope["evidence"]
        del row[KEY]
        coverage = row.get("file_evidence", row)["profile_coverage"]
        coverage.pop(KEY, None)
        coverage.pop("acquisition_identity", None)
    for mixed in ((legacy[0], pair[1]), (pair[0], legacy[1])):
        with pytest.raises(ValueError, match="source_acquisition_binding_mismatch"):
            reuse(context, snapshot, *mixed)
    limited, analysis = reuse(context, snapshot, *legacy)
    assert limited["required_source_evidence_complete"] is False
    assert analysis["profile_coverage"]["inventory_complete"] is False
    assert analysis["profile_coverage"][KEY] == "unavailable"
    assert _github_access_report_snapshot(snapshot, limited) is not None
    assert _github_access_report_snapshot(snapshot, dict(repo, required_source_evidence_complete=False)) is None
    limited["provider_access_binding_consistent"] = False
    assert _github_access_report_snapshot(snapshot, limited) is None


def test_authenticated_access_truth_is_boolean_and_never_persists_secret() -> None:
    context = _context()
    snapshot = _snapshot(context)
    snapshot.update(
        {
            "provider": "github",
            "provider_instance": "github.com",
            "provider_access_observed": True,
            "access_mode": "authenticated_read_only",
            "credential_used": True,
        }
    )
    repository, _ = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=FakeSnapshotClient(credential_used=True),
    )

    assert repository["provider_access_mode"] == "authenticated_read_only"
    assert repository["provider_credential_used"] is True
    serialized = json.dumps(repository, sort_keys=True)
    assert "sentinel-provider-secret" not in serialized
    assert "Authorization" not in serialized


def test_snapshot_collection_access_drift_fails_closed_without_api_calls() -> None:
    context = _context()
    snapshot = _snapshot(context)
    snapshot.update(
        {
            "provider": "github",
            "provider_instance": "github.com",
            "provider_access_observed": True,
            "access_mode": "anonymous_public",
            "credential_used": False,
        }
    )
    client = FakeSnapshotClient(credential_used=True)

    repository, complexity = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=client,
    )

    assert repository["status"] == "unavailable"
    assert complexity["status"] == "unavailable"
    assert repository["provider_access_binding_consistent"] is False
    assert "changed after the immutable snapshot" in (
        repository["unavailable_data_notes"][0]
    )
    assert client.calls == []


def test_truncated_source_tree_is_not_claimed_as_complete(monkeypatch) -> None:
    monkeypatch.setattr("nico.snapshot_repository_evidence._public_git_profile",
                        lambda *args: (None, "no fallback in this fixture"))
    context = _context()
    snapshot = _snapshot(context)
    repository, _ = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=FakeSnapshotClient(tree_truncated=True),
    )

    assert repository["status"] == "attached"
    assert repository["required_source_evidence_complete"] is False
    states = {
        item["capability"]: item["state"]
        for item in repository["provider_capability_states"]
    }
    assert states["tree"] == "supported_limited"
    assert any(
        "truncated" in note.casefold()
        for note in repository["provider_collection_limitations"]
    )


def test_rate_limited_optional_capability_is_explicit() -> None:
    context = _context()
    snapshot = _snapshot(context)
    repository, _ = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=FakeSnapshotClient(
            pull_error="GitHub returned 429: rate limit reached"
        ),
    )

    assert repository["status"] == "attached"
    assert repository["required_source_evidence_complete"] is True
    assert repository["provider_rate_limit_state"]["limited"] is True
    states = {
        item["capability"]: item["state"]
        for item in repository["provider_capability_states"]
    }
    assert states["change_requests"] == "rate_limited"


def test_anonymous_required_source_uses_exact_git_when_api_tree_is_rate_limited(
    monkeypatch,
) -> None:
    context = _context()
    snapshot = _snapshot(context)
    snapshot.update(
        {
            "provider": "github",
            "provider_instance": "github.com",
            "provider_access_observed": True,
            "access_mode": "anonymous_public",
            "credential_used": False,
        }
    )
    fallback_profile = git_profile({"README.md": "# Exact public snapshot\n", "app.py": "value = 1\n"})
    fallback_profile["public_git_fallback_used"] = True
    snapshot["tree_sha"] = fallback_profile["tree_sha"]
    observed: list[tuple[str, str, str]] = []

    def public_profile(repository: str, commit_sha: str, tree_sha: str):
        observed.append((repository, commit_sha, tree_sha))
        return fallback_profile, ""

    monkeypatch.setattr(
        "nico.snapshot_repository_evidence._public_git_profile",
        public_profile,
    )

    repository, _ = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=FakeSnapshotClient(
            tree_error="GitHub returned 403: API rate limit exceeded"
        ),
    )

    assert observed == [
        (context["repository"], snapshot["commit_sha"], snapshot["tree_sha"])
    ]
    assert repository["status"] == "attached"
    assert repository["required_source_evidence_complete"] is True
    assert repository["provider_access_mode"] == "anonymous_public"
    assert repository["provider_credential_used"] is False
    assert repository["provider_rate_limit_state"]["limited"] is True
    assert (
        repository["required_source_acquisition"]
        == "credential_free_exact_sha_git"
    )
    assert repository["provider_source_fingerprint"].startswith("sha256:")
    assert repository["exact_source_locator_count"] == 2
    assert any(
        "credential-free exact-SHA Git" in note
        for note in repository["provider_collection_limitations"]
    )


def test_explicit_anonymous_collection_prefers_exact_git_before_api_quota_is_exhausted(
    monkeypatch,
) -> None:
    context = _context()
    context.update(
        {
            "provider_access_mode": "anonymous_public",
            "provider_credential_used": False,
        }
    )
    snapshot = _snapshot(context)
    client = FakeSnapshotClient()
    fallback_profile = git_profile({"README.md": "# Exact public snapshot\n", "app.py": "value = 1\n"})
    fallback_profile["public_git_fallback_used"] = True
    snapshot["tree_sha"] = fallback_profile["tree_sha"]
    observed: list[tuple[str, str, str]] = []

    def public_profile(repository: str, commit_sha: str, tree_sha: str):
        observed.append((repository, commit_sha, tree_sha))
        return fallback_profile, ""

    monkeypatch.setattr(
        "nico.snapshot_repository_evidence._public_git_profile",
        public_profile,
    )

    repository, _ = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=client,
    )

    assert observed == [
        (context["repository"], snapshot["commit_sha"], snapshot["tree_sha"])
    ]
    assert all(
        "/git/trees/" not in url and "/contents" not in url
        for url, _params in client.calls
    )
    assert repository["required_source_evidence_complete"] is True
    assert repository["required_source_acquisition"] == "credential_free_exact_sha_git"
    assert repository["exact_source_locator_count"] == 2
    assert any(
        "preserve the anonymous public access binding" in note
        for note in repository["provider_collection_limitations"]
    )


def test_explicit_anonymous_collection_ignores_configured_runtime_credential(
    monkeypatch,
) -> None:
    context = _context()
    context.update(
        {
            "provider_access_mode": "anonymous_public",
            "provider_credential_used": False,
        }
    )
    snapshot = _snapshot(context)
    configured = FakeSnapshotClient(
        credential_used=True,
        tree_error="GitHub returned 403: API rate limit exceeded",
    )
    fallback_profile = git_profile({"README.md": "# Exact public snapshot\n", "app.py": "value = 1\n"})
    fallback_profile["public_git_fallback_used"] = True
    snapshot["tree_sha"] = fallback_profile["tree_sha"]

    monkeypatch.setattr(
        "nico.snapshot_repository_evidence.GitHubAssessmentClient",
        lambda: configured,
    )
    monkeypatch.setattr(
        "nico.snapshot_repository_evidence._public_git_profile",
        lambda *_args: (fallback_profile, ""),
    )

    repository, _ = collect_snapshot_repository_evidence(context, snapshot)

    assert configured.access_mode == "anonymous_public"
    assert configured.credential_used is False
    assert not any(
        str(key).casefold() == "authorization" for key in configured.headers
    )
    assert repository["provider_access_mode"] == "anonymous_public"
    assert repository["provider_credential_used"] is False
    assert repository["required_source_evidence_complete"] is True
    assert repository["required_source_acquisition"] == "credential_free_exact_sha_git"


def test_public_git_profile_rejects_untrusted_identity_before_execution(
    monkeypatch,
) -> None:
    def prohibited(*_args, **_kwargs):
        raise AssertionError("invalid identity must not reach Git execution")

    monkeypatch.setattr(
        "nico.snapshot_repository_evidence.subprocess.run",
        prohibited,
    )

    profile, error = _public_git_profile(
        "owner/repo;touch-pwned",
        "a" * 40,
        "b" * 40,
    )
    assert profile is None
    assert error == "public_git_invalid_repository"

    profile, error = _public_git_profile(
        "owner/repo",
        "--upload-pack=malicious",
        "b" * 40,
    )
    assert profile is None
    assert error == "public_git_invalid_commit_sha"

    profile, error = _public_git_profile(
        "owner/repo",
        "a" * 40,
        "not-a-tree",
    )
    assert profile is None
    assert error == "public_git_invalid_tree_sha"


def test_authenticated_required_source_never_uses_public_git_fallback(
    monkeypatch,
) -> None:
    context = _context()
    snapshot = _snapshot(context)
    snapshot.update(
        {
            "provider": "github",
            "provider_instance": "github.com",
            "provider_access_observed": True,
            "access_mode": "authenticated_read_only",
            "credential_used": True,
        }
    )

    def prohibited(*_args):
        raise AssertionError("authenticated evidence must not use public Git fallback")

    monkeypatch.setattr(
        "nico.snapshot_repository_evidence._public_git_profile",
        prohibited,
    )
    repository, _ = collect_snapshot_repository_evidence(
        context,
        snapshot,
        client=FakeSnapshotClient(
            credential_used=True,
            tree_error="GitHub returned 403: permission denied",
        ),
    )

    assert repository["status"] == "attached"
    assert repository["required_source_evidence_complete"] is False
    assert repository["provider_credential_used"] is True


def test_mismatched_snapshot_identity_is_unavailable_without_api_calls():
    context = _context()
    snapshot = _snapshot(context)
    snapshot["run_id"] = "different-run"
    client = FakeSnapshotClient()

    repository, complexity = collect_snapshot_repository_evidence(context, snapshot, client=client)

    assert repository["status"] == "unavailable"
    assert complexity["status"] == "unavailable"
    assert "matching run and repository identity" in repository["unavailable_data_notes"][0]
    assert client.calls == []


def test_future_activity_cannot_change_snapshot_code_signals():
    context = _context()
    snapshot = _snapshot(context)
    repository, complexity = collect_snapshot_repository_evidence(context, snapshot, client=FakeSnapshotClient())

    assert repository["file_evidence"]["files_profiled"] == 6
    assert repository["architecture_evidence"]["source_file_count"] == 2
    assert repository["activity_evidence"]["commits_returned"] == 1
    assert repository["activity_evidence"]["pull_requests_returned"] == 1
    assert complexity["profiled_file_count"] == 6
    assert repository["snapshot_commit_sha"] == "a" * 40


def test_installed_collector_retains_source_observations_through_stage_context(tmp_path):
    # Bootstrap installs process-global renderer bindings. Keep this installed
    # integration check isolated from legacy publication tests in the same shard.
    import os
    import subprocess
    import sys
    from pathlib import Path
    from tests.owned_worker_environment import owned_worker_environment
    if os.environ.get('NICO_CAPTURE_TEST_CHILD') != '1':
        environment = owned_worker_environment(Path(__file__).resolve().parents[1], tmp_path, os.environ)
        environment['NICO_CAPTURE_TEST_CHILD'] = '1'
        completed = subprocess.run([sys.executable, '-m', 'pytest', '-q',
            __file__ + '::test_installed_collector_retains_source_observations_through_stage_context'],
            env=environment, capture_output=True, text=True, timeout=60)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return
    from nico.api import final_report_worker_bootstrap
    from nico import comprehensive_native_providers as providers
    from nico.comprehensive_run_service import _prior_stage_results_for_stage
    from nico.candidate_investigation_pipeline_v1 import investigate_register
    context = _context()
    snapshot = _snapshot(context)
    context['commit_sha'] = snapshot['commit_sha']
    bundle, _ = providers.collect_snapshot_repository_evidence(context, snapshot, client=FakeSnapshotClient())
    # Capture no longer runs before candidates exist. Installed wrappers must not
    # silently reintroduce the first pass and double the aggregate source budget.
    assert 'candidate_source_observations' not in bundle
    assert bundle['architecture_evidence']['source_observation']
