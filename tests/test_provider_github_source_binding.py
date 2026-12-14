"""Exercise manual provider proof using only in-memory GitHub responses."""
import json
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

from scripts import provider_live_acceptance as provider

REPOSITORY = "Owned/Native"
ROOT = "/repos/" + REPOSITORY
COMMIT = "a" * 40
TREE = "b" * 40
WORKFLOW = dict(workflow_sha="c" * 40, workflow_run_id="17", workflow_run_attempt="1")
ACCESS = provider.ANONYMOUS_PUBLIC


def mock_github(monkeypatch, *, revision=COMMIT, change=None, mode=ACCESS):
    monkeypatch.setattr(provider, "os", SimpleNamespace(environ={}))
    seen = []
    private = mode == provider.AUTHENTICATED_READ_ONLY
    if private:
        monkeypatch.setattr(provider, "authorization_headers", lambda _: {"Authorization": "inert"})

    def build(name, access):
        assert name == "github" and mode == access
        number = len(seen) + 1
        paths = []
        tree = "9" * 40 if change == "tree_drift" and number == 2 else TREE
        seen.append(paths)

        def respond(request):
            path = request.url.path.removeprefix(ROOT)
            assert request.method == "GET" and request.url.path == ROOT + path
            assert ("authorization" in request.headers) is private
            paths.append(path)
            if not path:
                if change == "denied":
                    return httpx.Response(401, json={})
                data = {"id": 42, "full_name": REPOSITORY, "private": private, "default_branch": "current"}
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
        credential = SimpleNamespace(secret=SimpleNamespace(reveal=lambda: "inert-sentinel"),
                                     safe_metadata=lambda: {"secret_present": True}) if private else None
        client = provider.GitHubAcceptanceClient(client=http, credential_reference=ref, access_mode=mode,
                                                 credential=credential, retry_policy=provider.RetryPolicy())
        if change == "receipt_drift" and number == 2:
            collect = client.collect
            client.collect = lambda *a, **kw: replace(collect(*a, **kw), verified_source_tree="7" * 40)
        return provider.CollectorHandle(client, http, audit, credential, ref)

    monkeypatch.setattr(provider, "build_collector", build)
    return seen


def acquire(monkeypatch, *, revision=COMMIT, change=None, **options):
    seen = mock_github(monkeypatch, revision=revision, change=change)
    value = provider.run_acceptance(provider="github", repository=REPOSITORY, revision=revision,
                                    access_mode=ACCESS, **WORKFLOW, **options)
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


CHECKOUT_TREE = "1" * 40


def test_acquisition_cannot_be_restamped_with_another_workflow_tree(monkeypatch, tmp_path):
    value, _ = acquire(monkeypatch, workflow_tree=CHECKOUT_TREE)
    with pytest.raises(provider.LiveAcceptanceError):
        provider.write_receipt(value, tmp_path / "receipt.json", provider="github", workflow_tree="2" * 40,
                               evidence=json.dumps(value).encode(), release_fixture=False)


@pytest.mark.parametrize("field, changed", [
    ("authorization_header_observed", True), ("cookie_header_observed", True),
    ("secret_query_observed", True), ("approved_hosts", []), ("request_count", 0),
])
def test_summary_cannot_override_inconsistent_request_evidence(monkeypatch, field, changed):
    value, _ = acquire(monkeypatch)
    value["runs"][1]["request_contract"][field] = changed
    with pytest.raises(provider.LiveAcceptanceError):
        provider._verify_requested_scope(value, provider="github", repository=REPOSITORY, revision=COMMIT)


def manual(monkeypatch, tmp_path, *, verify=False, **changes):
    proof = tmp_path / "proof.json"
    options = dict(provider="github", repository=REPOSITORY, revision=COMMIT, access_mode=ACCESS,
                   expected_repository_id="42", expected_source_tree=TREE,
                   expected_workflow_sha=WORKFLOW["workflow_sha"], expected_workflow_tree=CHECKOUT_TREE,
                   workflow_tree=CHECKOUT_TREE, **WORKFLOW)
    options.update(changes)
    argv = ["provider_live_acceptance.py"]
    for key, value in options.items():
        if value is not None:
            argv.extend(["--" + key.replace("_", "-"), value])
    if verify:
        argv.extend(["--verify-artifact", str(proof), "--verify-requested-scope",
                     "--receipt", str(tmp_path / "receipt.json")])
    else:
        argv.extend(["--output", str(proof)])
    monkeypatch.setattr(sys, "argv", argv)
    return provider.main()


@pytest.mark.parametrize("options, previous_reads", [
    ({"expected_repository_id": "43"}, [""]),
    ({"expected_source_tree": "5" * 40}, ["", "/git/commits/" + COMMIT]),
    ({"expected_repository_id": ""}, []), ({"expected_source_tree": ""}, []),
    ({"expected_repository_id": "042"}, []), ({"revision": ""}, []),
    ({"expected_workflow_tree": "2" * 40}, []), ({"expected_workflow_sha": "2" * 40}, []),
    (dict.fromkeys(("expected_repository_id", "expected_source_tree",
                    "expected_workflow_tree", "expected_workflow_sha")), []),
])
def test_manual_dispatch_stops_at_first_unapproved_coordinate(monkeypatch, tmp_path, options, previous_reads):
    reads = mock_github(monkeypatch)
    assert manual(monkeypatch, tmp_path, **options) == 1
    assert reads == ([previous_reads] if previous_reads else [])
    assert json.loads((tmp_path / "proof.json").read_bytes())["status"] == "failed"


@pytest.mark.parametrize("change", ["repository_id", "source_tree", "workflow_tree", "missing_tree",
                                    "unbound", "different_dispatch", None])
def test_manual_receipt_verifies_dispatch_and_both_passes(monkeypatch, tmp_path, change):
    reads = mock_github(monkeypatch)
    assert manual(monkeypatch, tmp_path) == 0
    assert len(reads) == 2 and all(len(batch) == 3 for batch in reads)
    path, receipt = tmp_path / "proof.json", tmp_path / "receipt.json"
    proof = json.loads(path.read_bytes())
    options = {}
    if change in ("repository_id", "source_tree"):
        for row in proof["runs"]:
            row[change] = "43" if change == "repository_id" else "2" * 40
    elif change == "workflow_tree":
        proof["workflow_tree"] = "2" * 40
    elif change == "missing_tree":
        proof.pop("workflow_tree")
    elif change == "unbound":
        proof.pop("github_dispatch_sha256")
    elif change == "different_dispatch":
        options["expected_repository_id"] = "43"
    if change:
        path.write_text(json.dumps(proof))
        with pytest.raises(provider.LiveAcceptanceError):
            manual(monkeypatch, tmp_path, verify=True, **options)
        assert not receipt.exists()
    else:
        assert manual(monkeypatch, tmp_path, verify=True) == 0
        value = json.loads(receipt.read_bytes())
        assert value["evidence_sha256"] == sha256(path.read_bytes()).hexdigest()
        assert value["github_dispatch_sha256"] == proof["github_dispatch_sha256"]
        assert value["workflow_tree"] == CHECKOUT_TREE and value["workflow_identity"]["sha"] == WORKFLOW["workflow_sha"]
        assert value["repository_id"] == "42" and value["source_commit"] == COMMIT and value["source_tree"] == TREE
        assert "runs" not in value and REPOSITORY not in receipt.read_text()
        assert value["source_object_count"] == 1 and value["verified_passes"] == 2
        for row in proof["runs"]:
            for field in ("source_fingerprint", "source_inventory_fingerprint", "exact_source_inventory_fingerprint"):
                assert row[field] == value[field]
    assert len(reads) == 2


def test_both_manual_jobs_check_the_same_release_and_source_inputs_twice():
    workflow = yaml.safe_load(Path(".github/workflows/provider-live-acceptance.yml").read_text())
    inputs = workflow[True]["workflow_dispatch"]["inputs"]
    for name in ("anonymous-public", "authenticated-read-only"):
        job = workflow["jobs"][name]
        assert job["environment"] == "provider-live-acceptance"
        commands = [step["run"] for step in job["steps"] if "scripts/provider_live_acceptance.py" in step.get("run", "")]
        assert len(commands) == 2 and "--verify-requested-scope" in commands[1]
        for command in commands:
            assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in command
            assert '--workflow-tree "$(git rev-parse HEAD^{tree})"' in command
            for pin in ("expected_repository_id", "expected_source_tree", "expected_workflow_sha", "expected_workflow_tree"):
                assert inputs[pin]["type"] == "string"
                assert job["env"][pin.upper()] == "${{ inputs." + pin + " }}"
                assert f'--{pin.replace("_", "-")} "${{{pin.upper()}}}"' in command


@pytest.mark.parametrize("denied", [False, True])
def test_denial_only_never_fetches_commits_or_source_tree(monkeypatch, tmp_path, denied):
    reads = mock_github(monkeypatch, change="denied" if denied else None)
    options = dict(expected_outcome="authentication_required", revision="", expected_repository_id="",
                   expected_source_tree="", expected_workflow_tree="", expected_workflow_sha="")
    assert manual(monkeypatch, tmp_path, **options) == (0 if denied else 1)
    assert reads == [[""], [""]] if denied else reads == [[""]]
    if denied:
        assert manual(monkeypatch, tmp_path, verify=True, **options) == 0
        receipt = json.loads((tmp_path / "receipt.json").read_bytes())
        assert receipt["observed_outcome"] == "authentication_required"
        assert "source_commit" not in receipt and "source_tree" not in receipt


@pytest.mark.parametrize("changed", [
    dict(repository="Owned/Other"), dict(revision="9" * 40), dict(access_mode="authenticated_read_only"),
    dict(expected_outcome="success_or_authentication_required"), dict(workflow_sha="9" * 40),
    dict(workflow_tree="9" * 40),
])
def test_dispatch_cannot_be_reused_with_different_arguments(monkeypatch, changed):
    observed = mock_github(monkeypatch)
    options = dict(repository=REPOSITORY, revision=COMMIT, access_mode=ACCESS, expected_outcome="success",
                   workflow_tree=CHECKOUT_TREE, workflow_sha=WORKFLOW["workflow_sha"])
    dispatch = provider.GitHubDispatch(repository_id="42", source_tree=TREE, **options)
    with pytest.raises(provider.LiveAcceptanceError):
        provider.run_acceptance(provider="github", dispatch=dispatch, **{**WORKFLOW, **options, **changed})
    assert observed == []


def test_authenticated_receipt_requires_both_observed_authorized_reads(monkeypatch, tmp_path):
    mode = provider.AUTHENTICATED_READ_ONLY
    reads = mock_github(monkeypatch, mode=mode)
    assert manual(monkeypatch, tmp_path, access_mode=mode) == 0
    assert len(reads) == 2
    assert manual(monkeypatch, tmp_path, access_mode=mode, verify=True) == 0
    path = tmp_path / "receipt.json"
    assert json.loads(path.read_bytes())["credential_used"] is True
    path.unlink()
    proof = tmp_path / "proof.json"
    value = json.loads(proof.read_bytes())
    value["runs"][1]["request_contract"]["authorization_header_observed"] = False
    proof.write_text(json.dumps(value))
    with pytest.raises(provider.LiveAcceptanceError):
        manual(monkeypatch, tmp_path, access_mode=mode, verify=True)
    assert not path.exists() and len(reads) == 2


def test_bounded_receipt_cannot_copy_an_unverified_dispatch_digest(monkeypatch, tmp_path):
    value, _ = acquire(monkeypatch, workflow_tree=CHECKOUT_TREE)
    value["github_dispatch_sha256"] = "9" * 64
    with pytest.raises(provider.LiveAcceptanceError):
        provider.write_receipt(value, tmp_path / "receipt.json", provider="github", workflow_tree=CHECKOUT_TREE,
                               evidence=json.dumps(value).encode(), release_fixture=False)
