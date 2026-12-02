from __future__ import annotations

import httpx
import pytest

from nico.provider_credentials import EnvironmentCredentialResolver, build_reference
from nico.provider_live_clients import (
    AzureDevOpsClient,
    BitbucketCloudClient,
    GitLabClient,
    ProviderClientError,
    RetryPolicy,
)
from nico.provider_neutral_contract import ProviderKind


def _credential(provider: str, host: str, scheme: str = "bearer"):
    reference = build_reference(
        provider=provider,
        env_var="TOKEN",
        scheme=scheme,
        key_id=f"{provider}-test",
        allowed_hosts=(host,),
        scopes=("read",),
    )
    return EnvironmentCredentialResolver({"TOKEN": "secret"}).resolve(reference)


def _reference(provider: str, host: str, scheme: str = "bearer"):
    return build_reference(
        provider=provider,
        env_var="TOKEN",
        scheme=scheme,
        key_id=f"{provider}-anonymous-test",
        allowed_hosts=(host,),
        scopes=("read",),
    )


def test_gitlab_client_collects_exact_snapshot_and_adapts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers["PRIVATE-TOKEN"] == "secret"
        path = request.url.path
        if path.endswith("/repository/commits"):
            return httpx.Response(200, json=[{"id": "a" * 40}])
        if path.endswith("/repository/branches"):
            return httpx.Response(200, json=[{"name": "main"}])
        if path.endswith("/repository/tree"):
            return httpx.Response(
                200,
                json=[{"path": "src/app.py", "id": "f" * 40, "type": "blob"}],
            )
        if path.endswith("/merge_requests"):
            return httpx.Response(
                200,
                json=[
                    {
                        "iid": 7,
                        "title": "Repair",
                        "state": "merged",
                        "source_branch": "repair",
                        "target_branch": "main",
                        "author": {"username": "dev"},
                        "created_at": "2026-01-01T00:00:00Z",
                        "updated_at": "2026-01-02T00:00:00Z",
                        "merged_at": "2026-01-02T00:00:00Z",
                    }
                ],
            )
        if path.endswith("/pipelines"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 9,
                        "sha": "a" * 40,
                        "ref": "main",
                        "status": "success",
                        "created_at": "2026-01-01T00:00:00Z",
                        "web_url": "https://gitlab.example.com/pipelines/9",
                    }
                ],
            )
        if path.endswith("/issues") or path.endswith("/releases"):
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json={
                "id": 17,
                "path": "repo",
                "path_with_namespace": "group/repo",
                "namespace": "group",
                "default_branch": "main",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    collector = GitLabClient(
        instance_url="https://gitlab.example.com",
        credential=_credential("gitlab", "gitlab.example.com", "private_token"),
        client=client,
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )
    collection = collector.collect("group/repo")
    adapted = collection.adapt()

    assert collection.provider is ProviderKind.GITLAB
    assert collection.revision == "a" * 40
    assert adapted.warnings == ()
    assert adapted.envelope.snapshot.revision == "a" * 40
    assert adapted.envelope.change_requests[0].native_id == "7"
    assert adapted.envelope.ci_runs[0].revision == "a" * 40


def test_bitbucket_client_collects_cloud_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        path = request.url.path
        if path.endswith("/commits"):
            return httpx.Response(200, json={"values": [{"hash": "b" * 40}]})
        if path.endswith("/refs/branches"):
            return httpx.Response(200, json={"values": [{"name": "main"}]})
        if path.endswith("/pullrequests"):
            return httpx.Response(200, json={"values": []})
        if path.endswith("/pipelines/"):
            return httpx.Response(200, json={"values": []})
        if f"/src/{'b' * 40}/" in path:
            assert request.url.params.get("format") is None
            return httpx.Response(
                200,
                json={"values": [{"path": "src/app.py", "type": "commit_file", "commit": {"hash": "b" * 40}}]},
            )
        if path.endswith("/issues"):
            return httpx.Response(404, json={"error": "disabled"})
        return httpx.Response(
            200,
            json={
                "uuid": "repo-uuid",
                "slug": "repo",
                "workspace": {"slug": "workspace"},
                "mainbranch": {"name": "main"},
            },
        )

    collector = BitbucketCloudClient(
        credential=_credential("bitbucket", "api.bitbucket.org"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )
    collection = collector.collect("workspace/repo")
    adapted = collection.adapt()

    assert collection.revision == "b" * 40
    assert adapted.warnings == ()
    assert adapted.envelope.identity.repository_id == "repo-uuid"


def test_azure_client_collects_exact_build_revision() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"].startswith("Basic ")
        path = request.url.path
        if path.endswith("/commits"):
            return httpx.Response(200, json={"value": [{"commitId": "c" * 40}]})
        if path.endswith("/refs"):
            return httpx.Response(200, json={"value": [{"name": "refs/heads/main"}]})
        if path.endswith("/pullrequests"):
            return httpx.Response(200, json={"value": []})
        if path.endswith("/items"):
            return httpx.Response(
                200,
                json={"value": [{"path": "/src/app.py", "objectId": "f" * 40, "gitObjectType": "blob"}]},
            )
        if path.endswith("/_apis/build/builds"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": 11,
                            "sourceVersion": "c" * 40,
                            "sourceBranch": "refs/heads/main",
                            "status": "completed",
                            "result": "succeeded",
                            "definition": {"name": "CI"},
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "azure-repo",
                "name": "repo",
                "defaultBranch": "refs/heads/main",
                "project": {"name": "Project"},
            },
        )

    collector = AzureDevOpsClient(
        organization="Org",
        project="Project",
        credential=_credential("azure_devops", "dev.azure.com", "basic_token"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )
    collection = collector.collect("azure-repo")
    adapted = collection.adapt()

    assert collection.revision == "c" * 40
    assert adapted.warnings == ()
    assert adapted.envelope.ci_runs[0].revision == "c" * 40


def test_azure_anonymous_root_only_response_requires_read_only_authentication() -> None:
    revision = "c" * 40

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert "authorization" not in request.headers
        if path.endswith("/commits"):
            return httpx.Response(200, json={"value": [{"commitId": revision}]})
        if path.endswith("/items"):
            return httpx.Response(
                200,
                json={"value": [{"path": "/", "objectId": "d" * 40, "gitObjectType": "tree"}]},
            )
        if path.endswith("/refs"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(
            200,
            json={"id": "azure-repo", "name": "repo", "project": {"name": "Project"}},
        )

    collector = AzureDevOpsClient(
        organization="Org",
        project="Project",
        credential_reference=_reference("azure_devops", "dev.azure.com", "basic_token"),
        access_mode="anonymous_public",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )

    with pytest.raises(ProviderClientError, match="provider_read_only_authentication_required"):
        collector.collect("azure-repo")


def test_azure_auto_retries_root_only_source_once_with_configured_read_only_credential() -> None:
    revision = "c" * 40
    item_authorization: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/commits"):
            return httpx.Response(200, json={"value": [{"commitId": revision}]})
        if path.endswith("/items"):
            authenticated = "authorization" in request.headers
            item_authorization.append(authenticated)
            if not authenticated:
                return httpx.Response(
                    200,
                    json={"value": [{"path": "/", "objectId": "d" * 40, "gitObjectType": "tree"}]},
                )
            return httpx.Response(
                200,
                json={"value": [{"path": "/src/app.cs", "objectId": "e" * 40, "gitObjectType": "blob"}]},
            )
        if path.endswith("/refs") or path.endswith("/pullrequests"):
            return httpx.Response(200, json={"value": []})
        if path.endswith("/_apis/build/builds") or path.endswith("/_apis/distributedtask/environments"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(
            200,
            json={"id": "azure-repo", "name": "repo", "project": {"name": "Project"}},
        )

    collector = AzureDevOpsClient(
        organization="Org",
        project="Project",
        credential=_credential("azure_devops", "dev.azure.com", "basic_token"),
        access_mode="auto",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )

    collection = collector.collect("azure-repo")

    assert item_authorization == [False, True]
    assert collection.access_mode == "authenticated_read_only"
    assert collection.credential_used is True
    assert collection.adapt().warnings == ()


@pytest.mark.parametrize("provider", ("gitlab", "bitbucket", "azure_devops"))
def test_provider_metadata_with_no_commits_is_classified_as_empty_repository(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if provider == "gitlab":
        collector = GitLabClient(
            instance_url="https://gitlab.example.com",
            credential_reference=_reference("gitlab", "gitlab.example.com", "private_token"),
            access_mode="anonymous_public",
            retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
        )
        monkeypatch.setattr(
            collector,
            "_get",
            lambda *args, **kwargs: (
                {"id": 17, "path_with_namespace": "group/repo", "default_branch": "main"},
                None,
            ),
        )
        monkeypatch.setattr(collector, "_gitlab_pages", lambda *args, **kwargs: [])
        repository_id = "group/repo"
    elif provider == "bitbucket":
        collector = BitbucketCloudClient(
            credential_reference=_reference("bitbucket", "api.bitbucket.org"),
            access_mode="anonymous_public",
            retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
        )
        monkeypatch.setattr(
            collector,
            "_get",
            lambda *args, **kwargs: (
                {"uuid": "repo-uuid", "slug": "repo", "workspace": {"slug": "workspace"}},
                None,
            ),
        )
        monkeypatch.setattr(collector, "_bitbucket_pages", lambda *args, **kwargs: [])
        repository_id = "workspace/repo"
    else:
        collector = AzureDevOpsClient(
            organization="Org",
            project="Project",
            credential_reference=_reference("azure_devops", "dev.azure.com", "basic_token"),
            access_mode="anonymous_public",
            retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
        )
        monkeypatch.setattr(
            collector,
            "_get",
            lambda *args, **kwargs: (
                {"id": "azure-repo", "name": "repo", "project": {"name": "Project"}},
                None,
            ),
        )
        monkeypatch.setattr(collector, "_azure_pages", lambda *args, **kwargs: [])
        repository_id = "azure-repo"

    with pytest.raises(ProviderClientError, match="provider_repository_empty"):
        collector.collect(repository_id)


def test_rate_limit_retries_are_bounded() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={})
        path = request.url.path
        if path.endswith("/repository/commits"):
            return httpx.Response(200, json=[{"id": "d" * 40}])
        if path.endswith("/repository/tree"):
            return httpx.Response(
                200,
                json=[{"path": "src/app.py", "id": "f" * 40, "type": "blob"}],
            )
        if any(path.endswith(suffix) for suffix in ("/repository/branches", "/merge_requests", "/pipelines", "/issues", "/releases")):
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json={"id": 1, "path": "repo", "path_with_namespace": "group/repo",
                  "namespace": "group", "default_branch": "main"},
        )

    collector = GitLabClient(
        instance_url="https://gitlab.example.com",
        credential=_credential("gitlab", "gitlab.example.com", "private_token"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0, max_delay_seconds=0),
        sleeper=sleeps.append,
    )
    collection = collector.collect("group/repo")
    assert collection.revision == "d" * 40
    assert sleeps == [0]


def test_gitlab_anonymous_public_collection_sends_no_authorization_header() -> None:
    seen_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers)
        path = request.url.path
        if path.endswith("/repository/commits"):
            return httpx.Response(200, json=[{"id": "e" * 40}])
        if path.endswith("/repository/tree"):
            return httpx.Response(
                200,
                json=[{"path": "README.md", "id": "f" * 40, "type": "blob"}],
            )
        if request.url.raw_path.split(b"?", 1)[0].endswith(b"/projects/group%2Frepo"):
            return httpx.Response(
                200,
                json={
                    "id": 17,
                    "path": "repo",
                    "path_with_namespace": "group/repo",
                    "namespace": {"path": "group"},
                    "default_branch": "main",
                    "visibility": "public",
                },
            )
        return httpx.Response(200, json=[])

    collector = GitLabClient(
        instance_url="https://gitlab.example.com",
        credential_reference=_reference(
            "gitlab", "gitlab.example.com", "private_token"
        ),
        access_mode="anonymous_public",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )

    collection = collector.collect("group/repo")

    assert collection.access_mode == "anonymous_public"
    assert collection.credential_used is False
    assert seen_headers
    assert all("authorization" not in headers for headers in seen_headers)
    assert all("private-token" not in headers for headers in seen_headers)


def test_anonymous_provider_session_cookie_is_never_replayed() -> None:
    seen_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers)
        assert "cookie" not in request.headers
        path = request.url.path
        if request.url.raw_path.split(b"?", 1)[0].endswith(b"/projects/group%2Frepo"):
            return httpx.Response(
                200,
                headers={"Set-Cookie": "provider-session=anonymous; Path=/"},
                json={
                    "id": 17,
                    "path": "repo",
                    "path_with_namespace": "group/repo",
                    "namespace": {"path": "group"},
                    "default_branch": "main",
                    "visibility": "public",
                },
            )
        if path.endswith("/repository/commits"):
            return httpx.Response(200, json=[{"id": "e" * 40}])
        if path.endswith("/repository/tree"):
            return httpx.Response(
                200,
                json=[{"path": "README.md", "id": "f" * 40, "type": "blob"}],
            )
        return httpx.Response(200, json=[])

    collector = GitLabClient(
        instance_url="https://gitlab.example.com",
        credential_reference=_reference(
            "gitlab", "gitlab.example.com", "private_token"
        ),
        access_mode="anonymous_public",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(base_delay_seconds=0, max_delay_seconds=0),
    )

    collection = collector.collect("group/repo")

    assert collection.credential_used is False
    assert len(seen_headers) > 1


def test_anonymous_required_source_auth_challenge_is_not_retried() -> None:
    requests = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(403, json={"message": "forbidden"})

    collector = GitLabClient(
        instance_url="https://gitlab.example.com",
        credential_reference=_reference(
            "gitlab", "gitlab.example.com", "private_token"
        ),
        access_mode="anonymous_public",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0, max_delay_seconds=0),
    )

    with pytest.raises(Exception, match="provider_read_only_authentication_required"):
        collector.collect("group/private")
    assert requests == 1


@pytest.mark.parametrize("other", [
    "https://api.bitbucket.org/2.0/repositories/other/repo/src/revision/?page=2",
    "https://api.bitbucket.org:8443/2.0/repositories/owned/repo/src/revision/?page=2",
])
def test_bitbucket_continuation_stays_on_pinned_resource(other):
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"values": [], "next": other})
    with BitbucketCloudClient(credential_reference=_reference("bitbucket", "api.bitbucket.org"),
                              client=httpx.Client(transport=httpx.MockTransport(respond))) as collector:
        with pytest.raises(ProviderClientError, match="provider_pagination_scope_mismatch"):
            collector._bitbucket_pages("https://api.bitbucket.org/2.0/repositories/owned/repo/src/revision/")
    assert len(requests) == 1


def test_gitlab_mismatched_name_stops_before_any_source_request():
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"id": 23, "path_with_namespace": "someone/else"})
    with httpx.Client(transport=httpx.MockTransport(respond), auth=("unrelated", "credential"),
                      params={"access_token": "ambient"}, headers={"X-API-Key": "ambient"},
                      cookies={"session": "ambient"}) as transport:
        collector = GitLabClient(credential_reference=_reference("gitlab", "gitlab.com"),
                                 client=transport, access_mode="anonymous_public")
        with pytest.raises(ProviderClientError, match="provider_repository_identity_mismatch"):
            collector.collect("owned/repo", revision="a" * 40)
    assert len(requests) == 1
    assert not {"authorization", "x-api-key", "cookie"}.intersection(requests[0].headers)
    assert "access_token" not in requests[0].url.params
