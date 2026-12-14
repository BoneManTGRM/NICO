"""Exercise manual provider proof using only in-memory GitHub responses."""
import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from scripts import provider_live_acceptance as provider

REPOSITORY = "Owned/Native"
ROOT = "/repos/" + REPOSITORY
COMMIT = "a" * 40
TREE = "b" * 40
WORKFLOW = dict(workflow_sha="c" * 40, workflow_run_id="17", workflow_run_attempt="1")
ACCESS = provider.ANONYMOUS_PUBLIC


def acquire(monkeypatch, *, revision=COMMIT, change=None):
    monkeypatch.setattr(provider, "os", SimpleNamespace(environ={}))
    seen = []

    def build(name, mode):
        assert name == "github" and mode == ACCESS
        number = len(seen) + 1
        paths = []
        tree = "9" * 40 if change == "tree_drift" and number == 2 else TREE
        seen.append(paths)

        def respond(request):
            path = request.url.path.removeprefix(ROOT)
            assert request.method == "GET" and request.url.path == ROOT + path
            assert "authorization" not in request.headers
            paths.append(path)
            if not path:
                data = {"id": 42, "full_name": REPOSITORY, "private": False, "default_branch": "current"}
                if change == "repository":
                    data["full_name"] = "Owned/Other"
                elif change == "missing_id":
                    data.pop("id")
            elif path == "/commits/current":
                assert number == 1 and not revision
                data = {"sha": COMMIT, "commit": {"tree": {"sha": TREE}}}
            elif path == "/git/commits/" + COMMIT:
                data = {"sha": COMMIT, "tree": {"sha": tree}}
                if change == "commit":
                    data["sha"] = "d" * 40
            elif path == "/git/trees/" + tree:
                assert dict(request.url.params) == {"recursive": "1"}
                unit = {"type": "blob", "mode": "100644", "path": "main.c", "size": 42, "sha": "f" * 40}
                data = {"sha": tree, "truncated": False, "tree": [unit]}
                if change == "tree":
                    data["sha"] = COMMIT
                elif change == "truncation_unknown":
                    data.pop("truncated")
                elif change == "missing_blob":
                    unit.pop("sha")
                elif change == "duplicate":
                    data["tree"].append(unit)
                elif change == "incomplete":
                    data["tree"].append(None)
                elif change == "drift" and number == 2:
                    unit["sha"] = "e" * 40
            else:
                pytest.fail(f"unexpected read {path}")
            return httpx.Response(200, json=data)

        audit = provider.RequestContractAudit(mode)
        http = httpx.Client(transport=httpx.MockTransport(respond), event_hooks={"request": [audit.inspect]})
        ref = provider._credential_reference("github")
        client = provider.GitHubAcceptanceClient(client=http, credential_reference=ref,
                                                 retry_policy=provider.RetryPolicy())
        if change == "receipt_drift" and number == 2:
            collect = client.collect
            client.collect = lambda *a, **kw: replace(collect(*a, **kw), verified_source_tree="7" * 40)
        return provider.CollectorHandle(client, http, audit, None, ref)

    monkeypatch.setattr(provider, "build_collector", build)
    value = provider.run_acceptance(provider="github", repository=REPOSITORY, revision=revision,
                                    access_mode=ACCESS, **WORKFLOW)
    return value, seen


@pytest.mark.parametrize("revision", ["", COMMIT])
def test_manual_passes_use_the_same_exact_commit_and_root_tree(monkeypatch, tmp_path, revision):
    value, seen = acquire(monkeypatch, revision=revision)
    commit_path, tree_path = "/git/commits/" + COMMIT, "/git/trees/" + TREE
    assert seen == [["", commit_path if revision else "/commits/current", tree_path],
                    ["", commit_path, tree_path]]
    raw = json.dumps(value).encode()
    checked = provider.verify_artifact(raw, access_mode=ACCESS, expected_outcome="success", **WORKFLOW)
    provider._verify_requested_scope(checked, provider="github", repository=REPOSITORY, revision=revision)
    receipt = tmp_path / "receipt.json"
    provider.write_receipt(checked, receipt, provider="github", workflow_tree="1" * 40,
                           evidence=raw, release_fixture=False)
    result = json.loads(receipt.read_text())
    assert result["source_commit"] == COMMIT and result["source_tree"] == TREE
    assert result["repository_id"] == "42" and result["verified_passes"] == 2


@pytest.mark.parametrize("change", ["repository", "missing_id", "commit", "tree", "truncation_unknown",
                                    "missing_blob", "duplicate", "incomplete", "drift"])
def test_source_identity_must_be_stable_and_complete(monkeypatch, change):
    with pytest.raises(provider.LiveAcceptanceError):
        acquire(monkeypatch, change=change)


@pytest.mark.parametrize("revision", ["main", COMMIT[:12], " "])
def test_nonempty_manual_pin_cannot_be_a_moving_name(monkeypatch, revision):
    with pytest.raises(provider.LiveAcceptanceError, match="revision"):
        acquire(monkeypatch, revision=revision)


@pytest.mark.parametrize("change", ["both_trees", "object_count", "inventory", "locator_count", "truncated",
                                    "credential", "repository_id"])
def test_readback_rechecks_both_passes_even_without_dispatch_pin(monkeypatch, tmp_path, change):
    value, _ = acquire(monkeypatch)
    first, second = value["runs"]
    if change == "both_trees":
        first.pop("source_tree")
        second.pop("source_tree")
    elif change == "object_count":
        second["source_object_count"] = 0
    elif change == "inventory":
        second["source_inventory_fingerprint"] = "sha256:" + "0" * 64
    elif change == "locator_count":
        second["exact_source_locator_count"] = 2
    elif change == "truncated":
        second["pagination_complete"] = False
    elif change == "credential":
        second["credential_used"] = True
    else:
        second["repository_id"] = "43"
    with pytest.raises(provider.LiveAcceptanceError):
        provider._verify_requested_scope(value, provider="github", repository=REPOSITORY, revision="")
    receipt = tmp_path / "receipt.json"
    with pytest.raises(provider.LiveAcceptanceError):
        provider.write_receipt(value, receipt, provider="github", workflow_tree="1" * 40,
                               evidence=json.dumps(value).encode(), release_fixture=False)
    assert not receipt.exists()


@pytest.mark.parametrize("change", ["tree_drift", "receipt_drift"])
def test_same_inventory_under_another_root_tree_fails_before_passed_status(monkeypatch, change):
    with pytest.raises(provider.LiveAcceptanceError, match="provider_acceptance_stability_proof_failed"):
        acquire(monkeypatch, change=change)


def test_private_repository_still_works_with_the_authenticated_read_only_client(monkeypatch):
    # Inert transport and opaque sentinel, with no provider credentials.
    def respond(request):
        data = {
            ROOT: {"id": 42, "full_name": REPOSITORY, "private": True, "default_branch": "current"},
            f"{ROOT}/git/commits/{COMMIT}": {"sha": COMMIT, "tree": {"sha": TREE}},
            f"{ROOT}/git/trees/{TREE}": {"sha": TREE, "truncated": False, "tree": [
                {"type": "blob", "path": "main.c", "mode": "100644", "size": 42, "sha": "f" * 40}]},
        }
        return httpx.Response(200, json=data[request.url.path])

    monkeypatch.setattr(provider, "authorization_headers", lambda _: {})
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        client = provider.GitHubAcceptanceClient(
            client=http, credential_reference=provider._credential_reference("github"), credential=object(),
            access_mode=provider.AUTHENTICATED_READ_ONLY, retry_policy=provider.RetryPolicy())
        value = client.collect(REPOSITORY, revision=COMMIT)
    assert value.verified_source_tree == TREE and value.envelope.access.credential_used is True
    assert value.envelope.access.read_only is True
