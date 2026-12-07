from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from nico.provider_credentials import EnvironmentCredentialResolver, build_reference
from nico.provider_live_clients import ProviderCollection
from nico.provider_neutral_contract import ProviderKind
from scripts import provider_live_acceptance


@dataclass
class FakeCollector:
    revisions: list[str]
    provider: ProviderKind = ProviderKind.GITLAB
    page_counts: list[int] | None = None
    access_mode: str = "authenticated_read_only"
    credential_used: bool = True
    index: int = 0
    closed: bool = False

    def __post_init__(self) -> None:
        reference = build_reference(
            provider="gitlab",
            env_var="TOKEN",
            scheme="private_token",
            key_id="fake-live",
            allowed_hosts=("gitlab.example.com",),
            scopes=("read_api", "read_repository"),
        )
        self.credential = (
            EnvironmentCredentialResolver({"TOKEN": "never-export-me"}).resolve(reference)
            if self.credential_used
            else None
        )

    def collect(self, repository_id: str, *, revision: str = "") -> ProviderCollection:
        observed = self.revisions[min(self.index, len(self.revisions) - 1)]
        pages_fetched = (
            self.page_counts[min(self.index, len(self.page_counts) - 1)]
            if self.page_counts
            else 1
        )
        self.index += 1
        exact = revision or observed
        return ProviderCollection(
            provider=self.provider,
            repository_id="17",
            revision=exact,
            payload={
                "instance_url": "https://gitlab.example.com",
                "project": {
                    "id": 17,
                    "path": "repo",
                    "path_with_namespace": repository_id,
                    "namespace": "group",
                    "default_branch": "main",
                    "web_url": "https://gitlab.example.com/group/repo",
                },
                "revision": exact,
                "source_tree": [
                    {
                        "id": "f" * 40,
                        "path": "src/app.py",
                        "type": "blob",
                        "mode": "100644",
                    }
                ],
                "merge_requests": [],
                "pipelines": [{"id": 1, "sha": exact, "ref": "main", "status": "success"}],
                "capability_status": [
                    {"capability": "repository", "state": "supported", "reason": ""},
                    {"capability": "commits", "state": "supported", "reason": ""},
                    {"capability": "branches", "state": "supported", "reason": ""},
                    {"capability": "tree", "state": "supported", "reason": ""},
                    {"capability": "blobs", "state": "supported", "reason": ""},
                    {"capability": "source_links", "state": "supported", "reason": ""},
                ],
                "pagination_complete": True,
                "collection_limitations": [],
                "snapshot_manifest_sha256": "sha256:" + "1" * 64,
                "scopes": ["read_api", "read_repository"],
                "access_mode": self.access_mode,
                "credential_used": self.credential_used,
                "collected_at": f"2026-07-21T00:00:0{self.index}Z",
            },
            pages_fetched=pages_fetched,
            requests_made=2,
            collected_at=f"2026-07-21T00:00:0{self.index}Z",
            access_mode=self.access_mode,
            credential_used=self.credential_used,
        )

    def close(self) -> None:
        self.closed = True


class FakeRequestAudit:
    def __init__(self, authorization_header_observed: bool = True) -> None:
        self.authorization_header_observed = authorization_header_observed

    def safe_metadata(self) -> dict[str, object]:
        return {
            "request_count": 1,
            "authorization_header_observed": self.authorization_header_observed,
            "cookie_header_observed": False,
            "secret_query_observed": False,
        }


class FakeHandle:
    def __init__(self, collector: FakeCollector) -> None:
        self.collector = collector
        self.credential = collector.credential
        self.request_audit = FakeRequestAudit(collector.credential_used)

    def close(self) -> None:
        self.collector.close()


@pytest.mark.parametrize(
    "provider,host",
    (
        ("github", "api.github.com"),
        ("gitlab", "gitlab.com"),
        ("bitbucket_cloud", "api.bitbucket.org"),
        ("azure_devops", "dev.azure.com"),
    ),
)
def test_live_acceptance_builds_a_non_secret_host_policy(provider, host) -> None:
    reference = provider_live_acceptance._credential_reference(provider)

    assert reference.allowed_hosts == (host,)
    assert reference.env_var
    assert not hasattr(reference, "secret")


def test_required_source_evidence_failure_is_an_authentication_required_outcome() -> None:
    error = provider_live_acceptance.ProviderClientError(
        "provider_required_source_evidence_unavailable"
    )

    assert provider_live_acceptance._error_code(error) == (
        "provider_required_source_evidence_unavailable"
    )


def test_two_pass_acceptance_preserves_identity_without_exporting_secret(monkeypatch) -> None:
    collector = FakeCollector(["a" * 40, "a" * 40])
    monkeypatch.setattr(
        provider_live_acceptance,
        "build_collector",
        lambda provider, access_mode: FakeHandle(collector),
    )

    result = provider_live_acceptance.run_acceptance(
        provider="gitlab",
        repository="group/repo",
        revision="a" * 40,
        access_mode="authenticated_read_only",
        passes=2,
    )

    assert result["status"] == "passed"
    assert result["artifact_schema"] == "nico.provider_live_acceptance.v3"
    assert result["provider_support_maturity"] == "REAL_PROVIDER_INTEGRATION_PROVEN"
    assert result["public_anonymous_support_proven"] is False
    assert result["private_provider_support_proven"] is False
    assert result["passes_completed"] == 2
    assert all(result["proof"].values())
    assert len({item["repository_id"] for item in result["runs"]}) == 1
    assert len({item["revision"] for item in result["runs"]}) == 1
    assert all(item["source_object_count"] == 1 for item in result["runs"])
    assert all(item["exact_source_locator_count"] == 1 for item in result["runs"])
    assert "never-export-me" not in str(result)
    assert result["credential_metadata"]["secret_present"] is True
    assert result["credential_metadata"]["credential_used"] is True
    assert result["human_review_required"] is True
    assert result["human_approval_proven"] is False
    assert result["client_delivery_allowed"] is False
    assert collector.closed is True


def test_first_pass_pins_revision_for_second_pass(monkeypatch) -> None:
    collector = FakeCollector(["a" * 40, "b" * 40])
    monkeypatch.setattr(
        provider_live_acceptance,
        "build_collector",
        lambda provider, access_mode: FakeHandle(collector),
    )

    result = provider_live_acceptance.run_acceptance(
        provider="gitlab",
        repository="group/repo",
        revision="",
        access_mode="authenticated_read_only",
        passes=2,
    )
    assert result["expected_revision"] == "a" * 40
    assert {item["revision"] for item in result["runs"]} == {"a" * 40}


def test_complete_optional_pagination_count_may_vary_between_stable_source_passes(
    monkeypatch,
) -> None:
    collector = FakeCollector(["a" * 40, "a" * 40], page_counts=[8, 7])
    monkeypatch.setattr(
        provider_live_acceptance,
        "build_collector",
        lambda provider, access_mode: FakeHandle(collector),
    )

    result = provider_live_acceptance.run_acceptance(
        provider="gitlab",
        repository="group/repo",
        revision="a" * 40,
        access_mode="authenticated_read_only",
        passes=2,
    )

    assert result["proof"]["pagination_complete"] is True
    assert [item["pages_fetched"] for item in result["runs"]] == [8, 7]


def test_flexible_public_outcome_accepts_real_anonymous_success(monkeypatch) -> None:
    collector = FakeCollector(
        ["a" * 40, "a" * 40],
        access_mode="anonymous_public",
        credential_used=False,
    )
    monkeypatch.setattr(
        provider_live_acceptance,
        "_build_azure_collector",
        lambda repository, access_mode: (FakeHandle(collector), repository),
    )

    result = provider_live_acceptance.run_acceptance(
        provider="azure_devops",
        repository="Org/Project/Repo",
        revision="a" * 40,
        access_mode="anonymous_public",
        expected_outcome="success_or_authentication_required",
        passes=2,
    )

    assert result["observed_outcome"] == "success"
    assert result["public_anonymous_support_proven"] is True
    assert result["provider_support_maturity"] == "REAL_PROVIDER_INTEGRATION_PROVEN"


def test_flexible_public_outcome_accepts_stable_authentication_required(monkeypatch) -> None:
    class AuthenticationRequiredCollector:
        credential = None

        def collect(self, repository_id: str, *, revision: str = ""):
            raise provider_live_acceptance.ProviderClientError(
                "provider_read_only_authentication_required"
            )

        def close(self) -> None:
            return None

    collector = AuthenticationRequiredCollector()

    class AuthenticationRequiredHandle:
        credential = None
        request_audit = FakeRequestAudit(False)

        def __init__(self):
            self.collector = collector

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        provider_live_acceptance,
        "_build_azure_collector",
        lambda repository, access_mode: (AuthenticationRequiredHandle(), repository),
    )

    result = provider_live_acceptance.run_acceptance(
        provider="azure_devops",
        repository="Org/Project/Repo",
        revision="",
        access_mode="anonymous_public",
        expected_outcome="success_or_authentication_required",
        passes=2,
    )

    assert result["observed_outcome"] == "authentication_required"
    assert result["public_anonymous_support_proven"] is False
    assert result["provider_support_maturity"] == "IMPLEMENTED_BUT_UNPROVEN"
    assert result["proof"]["no_misleading_empty_report"] is True


def test_flexible_public_outcome_rejects_success_authentication_drift(monkeypatch) -> None:
    class DriftingCollector(FakeCollector):
        def collect(self, repository_id: str, *, revision: str = "") -> ProviderCollection:
            if self.index:
                raise provider_live_acceptance.ProviderClientError(
                    "provider_read_only_authentication_required"
                )
            return super().collect(repository_id, revision=revision)

    collector = DriftingCollector(
        ["a" * 40],
        access_mode="anonymous_public",
        credential_used=False,
    )
    monkeypatch.setattr(
        provider_live_acceptance,
        "_build_azure_collector",
        lambda repository, access_mode: (FakeHandle(collector), repository),
    )

    with pytest.raises(
        provider_live_acceptance.LiveAcceptanceError,
        match="provider_acceptance_outcome_drift",
    ):
        provider_live_acceptance.run_acceptance(
            provider="azure_devops",
            repository="Org/Project/Repo",
            revision="a" * 40,
            access_mode="anonymous_public",
            expected_outcome="success_or_authentication_required",
            passes=2,
        )


def test_acceptance_rejects_one_pass(monkeypatch) -> None:
    collector = FakeCollector(["a" * 40])
    monkeypatch.setattr(
        provider_live_acceptance,
        "build_collector",
        lambda provider, access_mode: FakeHandle(collector),
    )
    with pytest.raises(provider_live_acceptance.LiveAcceptanceError, match="requires_two_passes"):
        provider_live_acceptance.run_acceptance(
            provider="gitlab",
                repository="group/repo",
                revision="a" * 40,
                access_mode="authenticated_read_only",
                passes=1,
        )


def test_unsupported_provider_fails_before_credentials() -> None:
    with pytest.raises(provider_live_acceptance.LiveAcceptanceError, match="unsupported"):
        provider_live_acceptance.build_collector("unknown", "anonymous_public")


def test_provider_changes_trigger_three_public_proofs_and_azure_access_boundary() -> None:
    workflow = Path(".github/workflows/provider-live-acceptance.yml").read_text(
        encoding="utf-8"
    )

    assert "pull_request:" in workflow
    assert "push:" in workflow
    assert workflow.count("- nico/snapshot_repository_evidence.py") == 2
    assert "anonymous-public-release:" in workflow
    import yaml
    jobs = yaml.safe_load(workflow)["jobs"]
    release = jobs["anonymous-public-release"]
    other = jobs["anonymous-public-release-other"]
    assert release["environment"] == {"name": "provider-live-acceptance", "deployment": False}
    assert "environment" not in other and other["steps"] == release["steps"]
    assert release["permissions"] == {"contents": "read", "actions": "read"}
    cells = release["strategy"]["matrix"]["include"] + other["strategy"]["matrix"]["include"]
    assert [(cell["provider"], cell["expected_outcome"]) for cell in cells] == [
        ("github", "success"), ("gitlab", "success"), ("bitbucket_cloud", "success"),
        ("azure_devops", "authentication_required"),
    ]
    assert all("repository" not in cell and "revision" not in cell for cell in cells)
    owner_review, commission_guard, checkout = release["steps"][:3]
    assert owner_review["id"] == "owner_review" and owner_review["if"] == "matrix.provider == 'github'"
    assert "actions/checkout@" in checkout["uses"] and checkout["with"]["persist-credentials"] is False
    assert "NICO_PROVIDER_RELEASE_COMMISSION" in commission_guard["run"]
    setting = commission_guard["env"]["NICO_PROVIDER_RELEASE_COMMISSION"]
    assert "secrets.NICO_CI_GITHUB_FIXTURE" not in workflow
    assert all(key in setting for key in ("steps.owner_review.outputs.commission", "secrets.NICO_CI_GITLAB_FIXTURE",
                                          "secrets.NICO_CI_BITBUCKET_FIXTURE", "secrets.NICO_CI_AZURE_DENIAL_FIXTURE"))
    assert "inputs." not in setting
    for step in release["steps"]:
        if "--release-fixture" in step.get("run", ""):
            assert step["env"]["NICO_PROVIDER_RELEASE_COMMISSION"] == setting
            assert "--workflow-tree" in step["run"] and 'test "$(git rev-parse HEAD)" = "$ACCEPTANCE_SHA"' in step["run"]
    assert "--release-fixture" in workflow
    uploads = [step["with"]["path"] for step in release["steps"] if "actions/upload-artifact@" in step.get("uses", "")]
    assert uploads == ["audit-results/provider-receipt.json"]
    assert workflow.count("--passes 2") >= 3
    assert "github.event.pull_request.head.sha" in workflow
    assert workflow.count("expected_outcome: success\n") == 3
    assert "expected_outcome: authentication_required" in workflow
    assert "--workflow-sha \"${ACCEPTANCE_SHA}\"" in workflow
    assert "unset NICO_GITHUB_TOKEN GITHUB_TOKEN GH_TOKEN" in workflow
    assert "unset NICO_GITLAB_TOKEN GITLAB_TOKEN" in workflow
    assert "unset NICO_BITBUCKET_CLOUD_TOKEN BITBUCKET_TOKEN" in workflow
    assert "unset NICO_AZURE_DEVOPS_TOKEN" in workflow

@pytest.mark.parametrize("provider,repo,revision", [
    ("gitlab", "group/uncommissioned", "b" * 40),
    ("github", "other/repo", "a" * 40),
    ("github", provider_live_acceptance.RELEASE_REPOSITORY, "b" * 40),
])
def test_release_gate_stops_uncommissioned_sources_before_any_client(monkeypatch, provider, repo, revision):
    monkeypatch.setattr(provider_live_acceptance, "build_collector", lambda *_: pytest.fail("client constructed"))
    with pytest.raises(provider_live_acceptance.LiveAcceptanceError, match="not_commissioned"):
        provider_live_acceptance.run_acceptance(provider=provider, repository=repo, revision=revision,
                                                access_mode="anonymous_public", release_fixture=True)


_NATIVE_GUID = "12345678-1234-1234-1234-123456789abc"
_RELEASE_TREE = "b" * 40
_FIXTURE_REVISION = "a" * 40


def _native_fixture(provider):
    coordinates = {
        "gitlab": "17",
        "bitbucket_cloud": "owned/{" + _NATIVE_GUID + "}",
        "azure_devops": f"owned/{_NATIVE_GUID}/{_NATIVE_GUID}",
    }
    return dict(provider=provider, repository=coordinates[provider], release_tree=_RELEASE_TREE,
                revision="" if provider == "azure_devops" else _FIXTURE_REVISION)


def _commissioned_proof(monkeypatch, fixture, respond):
    # Exercise the actual CLI collectors and HTTP hooks on two fresh transports.
    # No request leaves the process.
    for name in provider_live_acceptance.PROVIDER_CREDENTIAL_ALIASES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", json.dumps(fixture))
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **options: client(transport=httpx.MockTransport(respond), **options))
    return provider_live_acceptance.run_acceptance(
        provider=fixture["provider"], repository="", revision="", access_mode="anonymous_public", passes=2,
        expected_outcome="authentication_required" if fixture["provider"] == "azure_devops" else "success",
        workflow_sha="c" * 40, workflow_run_id="101", workflow_run_attempt="2",
        workflow_tree=_RELEASE_TREE, release_fixture=True,
    )


@pytest.mark.parametrize("provider", ["gitlab", "bitbucket_cloud", "azure_devops"])
def test_separately_commissioned_provider_produces_bound_receipt(monkeypatch, tmp_path, provider):
    fixture = _native_fixture(provider)
    lookups = []

    def respond(request):
        assert request.method == "GET" and request.url.host == provider_live_acceptance._official_host(provider)
        assert "authorization" not in request.headers and "cookie" not in request.headers
        path = request.url.path
        if provider == "azure_devops":
            assert path == f"/owned/{_NATIVE_GUID}/_apis/git/repositories/{_NATIVE_GUID}"
            lookups.append(path)
            return httpx.Response(401, json={})
        if provider == "gitlab":
            assert path.startswith("/api/v4/projects/17")
            if path == "/api/v4/projects/17":
                lookups.append(path)
                data = {"id": 17, "path": "repo", "namespace": "owned", "path_with_namespace": "owned/repo"}
            elif path.endswith("/repository/commits"):
                assert request.url.params["ref_name"] == _FIXTURE_REVISION
                data = [{"id": _FIXTURE_REVISION}]
            elif path.endswith("/repository/tree"):
                assert request.url.params["ref"] == _FIXTURE_REVISION
                data = [{"path": "readme.txt", "id": "f" * 40, "type": "blob", "mode": "100644"}]
            else:
                data = []
        else:
            base = "/2.0/repositories/" + fixture["repository"]
            assert path.startswith(base)
            if path == base:
                lookups.append(path)
                data = {"uuid": "{" + _NATIVE_GUID + "}", "slug": "repo", "name": "repo",
                        "full_name": "owned/repo", "workspace": {"slug": "owned"}}
            elif path == f"{base}/commit/{_FIXTURE_REVISION}":
                data = {"hash": _FIXTURE_REVISION}
            elif path == f"{base}/src/{_FIXTURE_REVISION}/":
                data = {"values": [{"type": "commit_file", "path": "readme.txt",
                                    "commit": {"hash": _FIXTURE_REVISION}}]}
            else:
                data = {"values": []}
        return httpx.Response(200, json=data)

    raw = _commissioned_proof(monkeypatch, fixture, respond)
    assert len(lookups) == 2 and raw["passes_completed"] == 2
    evidence, receipt = tmp_path / "private.json", tmp_path / "bounded.json"

    def retain():
        evidence.write_text(json.dumps(raw))
        checked = provider_live_acceptance.verify_artifact(
            evidence, access_mode="anonymous_public", expected_outcome=raw["expected_outcome"],
            workflow_sha="c" * 40, workflow_run_id="101", workflow_run_attempt="2",
        )
        provider_live_acceptance.write_receipt(checked, receipt, provider=provider, workflow_tree=_RELEASE_TREE,
                                               evidence=evidence, release_fixture=True)

    retain()
    bounded = json.loads(receipt.read_bytes())
    assert bounded["release_commission_sha256"] == raw["release_commission_sha256"]
    assert set(bounded) == {"provider", "workflow_identity", "workflow_tree", "observed_outcome", "access_mode",
                            "verified_passes", "schema", "evidence_sha256", "release_commission_sha256"}
    assert bounded["observed_outcome"] == ("authentication_required" if provider == "azure_devops" else "success")
    receipt.unlink()
    raw["runs"][1].update({"http_status": 404} if provider == "azure_devops" else {"repository_id": "other"})
    with pytest.raises(provider_live_acceptance.LiveAcceptanceError):
        retain()
    assert not receipt.exists()


@pytest.mark.parametrize("changes,caller", [
    ({"provider": "gitlab"}, "bitbucket_cloud"), ({"release_tree": "d" * 40}, "gitlab"),
    ({"revision": "main"}, "gitlab"), ({"repository": "group/name"}, "gitlab"),
    ({"repository": "host/random-name"}, "azure_devops"), ({"repository": "../other"}, "bitbucket_cloud"),
    ({"repository": f"owned/00000000-0000-0000-0000-000000000000/{_NATIVE_GUID}"}, "azure_devops"),
    ({"repository": f"owned/{_NATIVE_GUID}/00000000-0000-0000-0000-000000000000"}, "azure_devops"),
    ({"other_key": "x"}, "gitlab"),
])
def test_malformed_or_cross_provider_commission_stops_before_client(monkeypatch, changes, caller):
    fixture = dict(_native_fixture(caller), **changes)
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", json.dumps(fixture))
    monkeypatch.setattr(provider_live_acceptance, "build_collector", lambda *_: pytest.fail("client constructed"))
    with pytest.raises(provider_live_acceptance.LiveAcceptanceError, match="not_commissioned"):
        provider_live_acceptance.run_acceptance(provider=caller, repository="", revision="",
            expected_outcome="authentication_required" if caller == "azure_devops" else "success",
            access_mode="anonymous_public", release_fixture=True, workflow_tree=_RELEASE_TREE)


@pytest.mark.parametrize("provider", ["gitlab", "bitbucket_cloud", "azure_devops"])
@pytest.mark.parametrize("field", ["provider", "release_tree", "repository", "revision"])
def test_release_commission_rejects_repeated_fields(monkeypatch, provider, field):
    fixture = _native_fixture(provider)
    # The last occurrence by itself is a valid commission.
    raw = "{" + json.dumps(field) + ': "ambiguous", ' + json.dumps(fixture)[1:]
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", raw)
    with pytest.raises(provider_live_acceptance.LiveAcceptanceError, match="not_commissioned"):
        provider_live_acceptance.ProviderReleaseFixture.commissioned(provider, _RELEASE_TREE)


@pytest.mark.parametrize("status", [200, 203, 302, 404, 429, 503])
def test_ambiguous_or_failed_azure_repository_is_not_denial(monkeypatch, status):
    fixture = _native_fixture("azure_devops")
    monkeypatch.setattr("nico.provider_live_clients.BaseProviderClient._delay", lambda *args: 0)
    def respond(request):
        assert request.url.path == f"/owned/{_NATIVE_GUID}/_apis/git/repositories/{_NATIVE_GUID}"
        return httpx.Response(status, json={"value": []})
    with pytest.raises((provider_live_acceptance.ProviderClientError, provider_live_acceptance.LiveAcceptanceError)):
        _commissioned_proof(monkeypatch, fixture, respond)


@pytest.mark.parametrize("case", ["valid", "wrong_sha", "wrong_root", "short_sha", "list", "bad_tree", "truncated"])
def test_commissioned_github_reads_only_exact_commit_and_complete_tree(case):
    module = provider_live_acceptance
    revision, tree = "a" * 40, "b" * 40
    pin = module.NicoGitHubSourcePin(revision, tree)
    repo = module.RELEASE_REPOSITORY
    root = f"/repos/{repo}"
    paths = []

    def respond(request):
        path = request.url.path
        paths.append(path)
        if path == root:
            return httpx.Response(200, json={"id": int(module.RELEASE_REPOSITORY_ID),
                                             "full_name": repo, "private": False, "default_branch": "main"})
        if path == f"{root}/commits/{revision}":
            assert not request.url.query
            commit = {"sha": {"wrong_sha": "0" * 40, "short_sha": revision[:7]}.get(case, revision),
                      "commit": {"tree": None if case == "bad_tree" else
                                 {"sha": "0" * 40 if case == "wrong_root" else tree}}}
            return httpx.Response(200, json=[commit] if case == "list" else commit,
                                  headers={"Link": '<https://api.github.com/unused>; rel="next"'})
        assert path == f"{root}/git/trees/{tree}"
        assert dict(request.url.params) == {"recursive": "1"}
        return httpx.Response(200, json={"sha": tree, "truncated": case == "truncated",
                                         "tree": [{"path": "README.md", "type": "blob", "sha": "1" * 40,
                                                   "mode": "100644", "size": 1}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        client = module.GitHubAcceptanceClient(client=http, credential_reference=module._credential_reference("github"),
                                               retry_policy=module.RetryPolicy())
        if case == "valid":
            result = client.collect(repo, revision=revision, release_pin=pin)
            assert (result.revision, result.pages_fetched, result.requests_made) == (revision, 2, 3)
        else:
            reason = "nico_github_tree_mismatch" if case == "truncated" else "nico_github_commit_mismatch"
            with pytest.raises(ValueError, match=reason):
                client.collect(repo, revision=revision, release_pin=pin)
    expected = [root, f"{root}/commits/{revision}"]
    if case in {"valid", "truncated"}:
        expected.append(f"{root}/git/trees/{tree}")
    assert paths == expected
