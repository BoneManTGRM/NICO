from __future__ import annotations

import json
from hashlib import sha256
import os
from pathlib import Path
import subprocess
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


SOURCE_PIN = acceptance.NicoGitHubSourcePin("1" * 40, "2" * 40)
RELEASE_SHA = "a" * 40
RELEASE_TREE = "b" * 40
WORKFLOW_SHA = "c" * 40
RELEASE_REF = "refs/pull/7/merge"


def configured_commission(monkeypatch):
    for var in acceptance.PROVIDER_CREDENTIAL_ALIASES:
        monkeypatch.delenv(var, raising=False)
    for name, value in {
        "GITHUB_WORKFLOW_REF": f"BoneManTGRM/NICO/.github/workflows/provider-live-acceptance.yml@{RELEASE_REF}",
        "GITHUB_WORKFLOW_SHA": WORKFLOW_SHA, "GITHUB_REPOSITORY": "BoneManTGRM/NICO",
        "GITHUB_REPOSITORY_ID": "1282576027", "GITHUB_REF": RELEASE_REF,
        "GITHUB_BASE_REF": "main", "HEAD_REPOSITORY_ID": "1282576027", "BASE_REPOSITORY_ID": "1282576027",
        "GITHUB_EVENT_NAME": "pull_request", "GITHUB_JOB": "anonymous-public-release", "ACCEPTANCE_SHA": RELEASE_SHA,
        "ACCEPTANCE_PROVIDER": "github", "GITHUB_RUN_ID": "12", "GITHUB_RUN_ATTEMPT": "3",
    }.items():
        monkeypatch.setenv(name, value)
    fields = [
        "nico-provider-github-environment-review-v2", "BoneManTGRM/NICO", "1282576027", "pull_request",
        RELEASE_REF, WORKFLOW_SHA, RELEASE_SHA, "12", "3", RELEASE_TREE, SOURCE_PIN.revision, SOURCE_PIN.root_tree,
    ]
    raw = "|".join(fields)
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", raw)
    return raw


def release_responses():
    commit = {"sha": SOURCE_PIN.revision, "commit": {"tree": {"sha": SOURCE_PIN.root_tree}}}
    tree = {"sha": SOURCE_PIN.root_tree, "truncated": False,
            "tree": [{"path": "demo.py", "type": "blob", "sha": "c" * 40, "size": 4}]}
    repo = {"id": int(acceptance.RELEASE_REPOSITORY_ID), "full_name": acceptance.RELEASE_REPOSITORY,
            "private": False, "default_branch": "main"}
    return [repo, commit, tree]


@pytest.mark.parametrize("stage", ["repository", "revision", "tree", "truncated"])
def test_release_acquisition_rejects_changed_provider_identity(stage):
    responses = release_responses()
    if stage == "repository":
        responses[0]["id"] += 1
    elif stage == "revision":
        responses[1]["sha"] = "d" * 40
    elif stage == "tree":
        responses[2]["sha"] = "d" * 40
    else:
        responses[2]["truncated"] = True
    client, http, requests, _ = github_client([httpx.Response(200, json=value) for value in responses])
    with http, pytest.raises(ValueError, match="mismatch"):
        client.collect(acceptance.RELEASE_REPOSITORY, revision=SOURCE_PIN.revision, release_pin=SOURCE_PIN)
    assert len(requests) == {"repository": 1, "revision": 2, "tree": 3, "truncated": 3}[stage]


def test_owned_two_pass_evidence_and_receipt(tmp_path, monkeypatch):
    commission = configured_commission(monkeypatch)
    clients = []
    original_client = httpx.Client

    def build(**options):
        requests = []
        clients.append(requests)
        responses = iter(release_responses())

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json=next(responses))

        return original_client(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(httpx, "Client", build)
    ident = dict(workflow_sha=RELEASE_SHA, workflow_run_id="12", workflow_run_attempt="3")
    raw = acceptance.run_acceptance(provider="github", repository="", revision="", access_mode="anonymous_public",
                                    release_fixture=True, workflow_tree=RELEASE_TREE, **ident)
    assert len(clients) == 2 and all(len(requests) >= 3 for requests in clients)
    assert all(requests[2].url.path.endswith("/git/trees/" + SOURCE_PIN.root_tree) for requests in clients)
    evidence, receipt = tmp_path / "private.json", tmp_path / "receipt.json"
    def write_receipt():
        evidence.write_text(json.dumps(raw))
        checked = acceptance.verify_artifact(evidence, access_mode="anonymous_public", expected_outcome="success", **ident)
        acceptance.write_receipt(checked, receipt, provider="github", evidence=evidence,
                                 workflow_tree=RELEASE_TREE, release_fixture=True)
    write_receipt()
    bounded = json.loads(receipt.read_text())
    assert bounded["release_commission_sha256"] == sha256(commission.encode()).hexdigest()
    assert (bounded["source_commit"], bounded["source_tree"]) == (SOURCE_PIN.revision, SOURCE_PIN.root_tree)
    assert bounded["repository_id"] == "1282576027"
    assert "runs" not in bounded and bounded["verified_passes"] == 2
    receipt.unlink()
    # The same evidence cannot be carried into a different authorization for this run.
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", commission.replace(SOURCE_PIN.root_tree, "f" * 40))
    with pytest.raises(acceptance.LiveAcceptanceError, match="fixture_mismatch"):
        write_receipt()
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", commission)
    for field in ("repository_id", "revision", "source_tree"):
        original = raw["runs"][1][field]
        raw["runs"][1][field] = "unbound"
        with pytest.raises(acceptance.LiveAcceptanceError, match="fixture_mismatch"):
            write_receipt()
        assert not receipt.exists()
        raw["runs"][1][field] = original


@pytest.mark.parametrize("field", range(12))
def test_incomplete_or_stale_commission_never_builds_provider_client(monkeypatch, field):
    fields = configured_commission(monkeypatch).split("|")
    fields[field] = "wrong"
    monkeypatch.setenv("NICO_PROVIDER_RELEASE_COMMISSION", "|".join(fields))
    monkeypatch.setattr(acceptance, "build_collector", lambda *_: pytest.fail("client constructed"))
    with pytest.raises(acceptance.LiveAcceptanceError, match="not_commissioned"):
        acceptance.run_acceptance(provider="github", repository="", revision="", access_mode="anonymous_public",
                                  release_fixture=True, workflow_sha=RELEASE_SHA, workflow_tree=RELEASE_TREE,
                                  workflow_run_id="12", workflow_run_attempt="3")


@pytest.mark.parametrize("change", [None, "NICO_PROVIDER_RELEASE_COMMISSION", "GITHUB_WORKFLOW_SHA",
                                     "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_REPOSITORY",
                                     "GITHUB_REPOSITORY_ID", "GITHUB_EVENT_NAME", "HEAD_REPOSITORY_ID",
                                     "BASE_REPOSITORY_ID", "GITHUB_REF", "GITHUB_BASE_REF", "ACCEPTANCE_SHA"])
def test_automatic_github_precheckout_gate(monkeypatch, tmp_path, change):
    import yaml

    configured_commission(monkeypatch)
    output = tmp_path / "step-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    if change:
        monkeypatch.setenv(change, "stale")
    job = yaml.safe_load(Path(".github/workflows/provider-live-acceptance.yml").read_bytes())["jobs"]["anonymous-public-release"]
    step = job["steps"][1]
    assert "actions/checkout@" in job["steps"][2]["uses"]
    result = subprocess.run(["bash", "-c", step["run"]], env=os.environ.copy(), capture_output=True)
    assert (result.returncode == 0) is (change is None)
    if change is None:
        assert output.read_text() == f"release_tree={RELEASE_TREE}\n"
    else:
        assert not output.exists()
    assert b"nico-provider-github-environment-review-v2" not in result.stdout + result.stderr


def test_automatic_review_requires_the_nico_owner_environment_and_exact_attempt(monkeypatch):
    import yaml

    job = yaml.safe_load(Path(".github/workflows/provider-live-acceptance.yml").read_bytes())["jobs"]["anonymous-public-release"]
    namespace = {"__name__": "offline_review_selection"}
    exec(compile(job["steps"][0]["run"], "<owner-review>", "exec"), namespace)
    select = namespace["approved_commission"]
    commission = configured_commission(monkeypatch)
    prefix = commission.rsplit("|", 3)[0] + "|"
    review = {"state": "approved", "user": {"type": "User", "id": 235159333},
              "environments": [{"id": 20889349075, "name": "provider-live-acceptance"}], "comment": commission}
    assert select([review], prefix) == commission
    for change in (
        {"state": "rejected"}, {"comment": "approved"}, {"comment": commission + "\nextra=1"},
        {"comment": commission.replace("|12|3|", "|12|2|")},
        {"user": {"type": "User", "id": 1}}, {"environments": [{"id": 2, "name": "provider-live-acceptance"}]},
        {"environments": [{"id": 20889349075, "name": "other"}]},
    ):
        with pytest.raises(SystemExit):
            select([review | change], prefix)
    with pytest.raises(SystemExit):
        select([review, review | {"comment": commission[:-1] + ("1" if commission[-1] == "0" else "0")}], prefix)


def test_following_github_commit_page_preserves_pin_and_cursor():
    next_url = (f"https://api.github.com/repositories/{acceptance.RELEASE_REPOSITORY_ID}/commits"
                f"?sha={SOURCE_PIN.revision}&per_page=1&page=2")
    client, http, requests, _ = github_client([
        httpx.Response(200, json=[{"sha": SOURCE_PIN.revision}], headers={"Link": f'<{next_url}>; rel="next"'}),
        httpx.Response(200, json=[]),
    ])
    with http:
        commits = client._pages(f"https://api.github.com/repos/{acceptance.RELEASE_REPOSITORY}/commits",
                                {"sha": SOURCE_PIN.revision, "per_page": 1}, required=True)
    assert commits == [{"sha": SOURCE_PIN.revision}]
    assert str(requests[1].url) == next_url
