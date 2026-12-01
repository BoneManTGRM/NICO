from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import httpx
import pytest

from nico.provider_live_clients import ProviderClientError, RetryPolicy
from scripts import provider_live_acceptance as acceptance


def github_client(responses, *, mode="anonymous_public", credential=None, attempts=3):
    requests, delays = [], []

    def respond(request):
        requests.append(request)
        return responses[min(len(requests) - 1, len(responses) - 1)]

    http = httpx.Client(transport=httpx.MockTransport(respond))
    client = acceptance.GitHubAcceptanceClient(
        credential_reference=acceptance._credential_reference("github"),
        credential=credential,
        client=http,
        retry_policy=RetryPolicy(max_attempts=attempts, max_delay_seconds=30),
        access_mode=mode,
        sleeper=delays.append,
        clock=lambda: 1000.0,
    )
    return client, http, requests, delays


def test_primary_rate_limit_preserves_evidence_without_early_retry_or_auth_fallback():
    reference = acceptance._credential_reference("github")
    credential = acceptance.EnvironmentCredentialResolver(
        {reference.env_var: "owned-fixture-credential-never-export"}
    ).resolve(reference)
    response = httpx.Response(403, headers={
        "x-ratelimit-remaining": "0", "x-ratelimit-reset": "1400",
        "x-ratelimit-limit": "60", "x-ratelimit-used": "60",
        "set-cookie": "private-value", "x-unrelated": "private-value",
    }, json={"message": "API rate limit exceeded for private-address"})
    client, http, requests, delays = github_client(
        [response], mode="auto", credential=credential
    )
    with http, pytest.raises(ProviderClientError) as caught:
        client._get("https://api.github.com/repos/octocat/Hello-World", required=True)
    error = caught.value
    assert error.code == "provider_rate_limited"
    assert error.status_code == 403
    assert error.retry_after_seconds == 401
    assert error.rate_limit_state == {"remaining": 0, "reset": 1400, "limit": 60, "used": 60}
    assert len(requests) == 1 and delays == []
    assert client.credential_used is False
    assert all("authorization" not in request.headers for request in requests)
    assert "private" not in json.dumps(error.rate_limit_state)


@pytest.mark.parametrize("status", [403, 429])
def test_rate_limit_honors_server_delay_before_bounded_retry(status):
    client, http, requests, delays = github_client([
        httpx.Response(status, headers={"retry-after": "3"}, json={}),
        httpx.Response(200, json={"id": 1}),
    ])
    with http:
        payload, _ = client._get("https://api.github.com/repos/octocat/Hello-World")
    assert payload == {"id": 1}
    assert len(requests) == 2 and delays == [3.0]
    assert all("authorization" not in request.headers for request in requests)


@pytest.mark.parametrize("headers,body", [
    ({}, {"message": "You have exceeded a secondary rate limit."}),
    ({"x-ratelimit-remaining": "0"}, {}),
    ({"retry-after": "100"}, {}),
])
def test_rate_limit_without_an_affordable_safe_wait_fails_after_one_request(headers, body):
    client, http, requests, delays = github_client([httpx.Response(403, headers=headers, json=body)])
    with http, pytest.raises(ProviderClientError, match="^provider_rate_limited$"):
        client._get("https://api.github.com/repos/octocat/Hello-World")
    assert len(requests) == 1 and delays == []


@pytest.mark.parametrize("status", [401, 403])
def test_real_access_denial_is_not_reclassified_as_rate_limiting(status):
    client, http, requests, delays = github_client([httpx.Response(status, json={})])
    with http, pytest.raises(ProviderClientError) as caught:
        client._get("https://api.github.com/repos/octocat/Hello-World")
    assert caught.value.code == "provider_read_only_authentication_required"
    assert caught.value.status_code == status
    assert len(requests) == 1 and delays == []


def test_retry_budget_is_not_reset_by_repeated_throttling():
    client, http, requests, delays = github_client([
        httpx.Response(429, headers={"retry-after": "2"}, json={})
    ])
    with http, pytest.raises(ProviderClientError, match="^provider_rate_limited$"):
        client._get("https://api.github.com/repos/octocat/Hello-World")
    assert len(requests) == 3 and delays == [2.0, 4.0]


@pytest.mark.parametrize("value", ["nan", "inf", "-2", "not-a-number"])
def test_invalid_retry_header_cannot_trigger_early_or_unbounded_sleep(value):
    client, http, requests, delays = github_client([
        httpx.Response(429, headers={"retry-after": value}, json={})
    ])
    with http, pytest.raises(ProviderClientError, match="^provider_rate_limited$") as caught:
        client._get("https://api.github.com/repos/octocat/Hello-World")
    assert len(requests) == 1 and delays == []
    assert caught.value.retry_after_seconds is None


def test_malformed_explicit_retry_signal_never_resolves_an_auto_credential():
    reference = acceptance._credential_reference("github")
    credential = acceptance.EnvironmentCredentialResolver(
        {reference.env_var: "owned-fixture-credential"}
    ).resolve(reference)
    client, http, requests, delays = github_client([
        httpx.Response(403, headers={"retry-after": "unparseable"}, json={})
    ], mode="auto", credential=credential)
    with http, pytest.raises(ProviderClientError, match="^provider_rate_limited$") as caught:
        client._get("https://api.github.com/repos/octocat/Hello-World", required=True)
    assert len(requests) == 1 and delays == []
    assert client.credential_used is False
    assert "authorization" not in requests[0].headers
    assert caught.value.retry_after_seconds is None


def test_failed_artifact_retains_status_without_claiming_acceptance_or_copying_raw_values():
    error = ProviderClientError("provider_rate_limited", status_code=403,
                               retryable=True, retry_after_seconds=401)
    error.rate_limit_state = {"remaining": 0, "reset": 1400,
                              "limit": "private-value", "set-cookie": "private-value"}
    args = SimpleNamespace(provider="github", repository="octocat/Hello-World",
                           access_mode="anonymous_public", expected_outcome="success",
                           workflow_sha="a" * 40, workflow_run_id="1", workflow_run_attempt="1")
    result = acceptance._failed_payload(args, error)
    assert result["http_status"] == 403
    assert result["retryable"] is True
    assert result["retry_after_seconds"] == 401
    assert result["rate_limit_state"] == {"remaining": 0, "reset": 1400}
    assert result["status"] == "failed"
    assert result["client_delivery_allowed"] is False
    assert result["human_approval_proven"] is False
    assert "private-value" not in json.dumps(result)
    assert acceptance._error_code(error) == "provider_acceptance_unexpected_provider_failure"


def test_cli_failure_artifact_contains_actual_response_status_and_no_response_body(monkeypatch, tmp_path):
    client, http, _, _ = github_client([
        httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1400"},
                       json={"message": "private-response-text"})
    ])

    def run(**kwargs):
        with http:
            return client.collect("octocat/Hello-World")

    out = tmp_path / "failure.json"
    monkeypatch.setattr(acceptance, "run_acceptance", run)
    monkeypatch.setattr(sys, "argv", ["provider_live_acceptance", "--repository",
                                   "octocat/Hello-World", "--output", str(out)])
    assert acceptance.main() == 1
    result = json.loads(out.read_text())
    assert result["status"] == "failed" and result["http_status"] == 403
    assert result["error_code"] == "provider_rate_limited"
    assert result["rate_limit_state"] == {"remaining": 0, "reset": 1400}
    assert "private-response-text" not in out.read_text()


def test_real_auth_denial_still_allows_previously_authorized_auto_fallback():
    reference = acceptance._credential_reference("github")
    credential = acceptance.EnvironmentCredentialResolver(
        {reference.env_var: "owned-fixture-credential"}
    ).resolve(reference)
    client, http, requests, delays = github_client([
        httpx.Response(401, json={}), httpx.Response(200, json={"id": 1})
    ], mode="auto", credential=credential)
    with http:
        result, _ = client._get("https://api.github.com/repos/octocat/Hello-World", required=True)
    assert result == {"id": 1}
    assert "authorization" not in requests[0].headers
    assert "authorization" in requests[1].headers
    assert client.credential_used is True and delays == []


def release_responses():
    commit = {"sha": acceptance.RELEASE_REVISION, "commit": {"tree": {"sha": acceptance.RELEASE_TREE}}}
    tree = {"sha": acceptance.RELEASE_TREE, "truncated": False,
            "tree": [{"path": "demo.py", "type": "blob", "sha": "c" * 40, "size": 4}]}
    repo = {"id": int(acceptance.RELEASE_REPOSITORY_ID), "full_name": acceptance.RELEASE_REPOSITORY,
            "private": False, "default_branch": "main"}
    return [repo, [commit], tree]


@pytest.mark.parametrize("stage", ["repository", "revision", "tree", "truncated"])
def test_release_acquisition_rejects_changed_provider_identity(stage):
    responses = release_responses()
    if stage == "repository":
        responses[0]["id"] += 1
    elif stage == "revision":
        responses[1][0]["sha"] = "d" * 40
    elif stage == "tree":
        responses[2]["sha"] = "d" * 40
    else:
        responses[2]["truncated"] = True
    client, http, requests, _ = github_client([httpx.Response(200, json=value) for value in responses])
    with http, pytest.raises(acceptance.LiveAcceptanceError, match="mismatch"):
        client.collect(acceptance.RELEASE_REPOSITORY, revision=acceptance.RELEASE_REVISION, release_fixture=True)
    assert len(requests) == {"repository": 1, "revision": 2, "tree": 3, "truncated": 3}[stage]


def test_owned_two_pass_evidence_and_receipt(tmp_path, monkeypatch):
    clients = []
    def build(*args):
        responses = [httpx.Response(200, json=part) for part in release_responses()]
        client, http, requests, _ = github_client(responses)
        clients.append(requests)
        return acceptance.CollectorHandle(client, http, acceptance.RequestContractAudit("anonymous_public"), None,
                                          acceptance._credential_reference("github"))
    monkeypatch.setattr(acceptance, "build_collector", build)
    ident = dict(workflow_sha="a" * 40, workflow_run_id="12", workflow_run_attempt="3")
    raw = acceptance.run_acceptance(provider="github", repository=acceptance.RELEASE_REPOSITORY,
                                    revision=acceptance.RELEASE_REVISION, access_mode="anonymous_public",
                                    release_fixture=True, **ident)
    assert len(clients) == 2 and all(len(requests) >= 3 for requests in clients)
    assert all(requests[2].url.path.endswith("/git/trees/" + acceptance.RELEASE_TREE) for requests in clients)
    evidence, receipt = tmp_path / "private.json", tmp_path / "receipt.json"
    def write_receipt():
        evidence.write_text(json.dumps(raw))
        checked = acceptance.verify_artifact(evidence, access_mode="anonymous_public", expected_outcome="success", **ident)
        acceptance.write_receipt(checked, receipt, provider="github", evidence=evidence,
                                 workflow_tree="b" * 40, release_fixture=True)
    write_receipt()
    bounded = json.loads(receipt.read_text())
    assert bounded["source_tree"] == acceptance.RELEASE_TREE
    assert "runs" not in bounded and bounded["verified_passes"] == 2
    receipt.unlink()
    raw["runs"][1]["repository_id"] = "1"
    with pytest.raises(acceptance.LiveAcceptanceError, match="fixture_mismatch"):
        write_receipt()
    assert not receipt.exists()


def test_following_github_commit_page_preserves_pin_and_cursor():
    next_url = (f"https://api.github.com/repositories/{acceptance.RELEASE_REPOSITORY_ID}/commits"
                f"?sha={acceptance.RELEASE_REVISION}&per_page=1&page=2")
    client, http, requests, _ = github_client([
        httpx.Response(200, json=[{"sha": acceptance.RELEASE_REVISION}], headers={"Link": f'<{next_url}>; rel="next"'}),
        httpx.Response(200, json=[]),
    ])
    with http:
        commits = client._pages(f"https://api.github.com/repos/{acceptance.RELEASE_REPOSITORY}/commits",
                                {"sha": acceptance.RELEASE_REVISION, "per_page": 1}, required=True)
    assert commits == [{"sha": acceptance.RELEASE_REVISION}]
    assert str(requests[1].url) == next_url
