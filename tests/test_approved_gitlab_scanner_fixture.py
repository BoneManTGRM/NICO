import json
from pathlib import Path

import httpx
import pytest

from scripts import approved_gitlab_scanner_fixture as approval


def reference():
    return {
        "path_with_namespace": "owned-fixture-test/nico-gitlab-ci-fixture",
        "project_id": 123,
        "namespace_id": 456,
        "commit_sha": approval.FIXTURE_COMMIT,
        "root_sha": approval.FIXTURE_ROOT,
    }


def write(path, record):
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def test_no_protected_approval_never_enables_live_integration(tmp_path, monkeypatch):
    proposed = write(tmp_path / "candidate", None)
    protected = tmp_path / "protected"
    monkeypatch.setenv("GITLAB_FIXTURE_URL", "https://example.invalid/other")
    assert approval.approval_state(proposed, protected) == ("unconfigured", None)
    assert approval.approval_state(proposed, write(protected, None)) == ("unconfigured", None)
    assert approval.approval_state(write(proposed, reference()), protected) == ("pending_change", None)


@pytest.mark.parametrize("change", [
    {"project_id": True}, {"namespace_id": 0}, {"path_with_namespace": "../other"},
    {"path_with_namespace": "https://elsewhere.invalid/repo"}, {"path_with_namespace": "owner/repo?ref=main"},
    {"commit_sha": "main"}, {"root_sha": "a" * 40}, {"extra_target": "example.invalid"},
])
def test_invalid_approval_fails_before_acquisition(tmp_path, change):
    path = write(tmp_path / "fixture", {**reference(), **change})
    with pytest.raises(ValueError):
        approval.approval_state(path, path)


def test_proposed_target_cannot_replace_an_approved_project(tmp_path):
    protected = write(tmp_path / "protected", reference())
    assert approval.approval_state(protected, protected) == ("approved", approval.GitLabFixture(**reference()))
    proposed = write(tmp_path / "candidate", {**reference(), "project_id": 999})
    assert approval.approval_state(proposed, protected) == ("pending_change", None)
    assert approval.approval_state(write(proposed, None), protected) == ("pending_change", None)


@pytest.mark.parametrize("drift", [
    {}, {"namespace": {"id": 1}}, {"id": 1}, {"visibility": "private"},
    {"path_with_namespace": "new-owner/new-project"},
    {"http_url_to_repo": "https://example.invalid/other.git"},
])
def test_anonymous_identity_lookup_rejects_transferred_or_renamed_project(monkeypatch, drift):
    fixture = approval.GitLabFixture(**reference())
    project = {
        "id": fixture.project_id, "path_with_namespace": fixture.path_with_namespace,
        "web_url": f"https://{fixture.repository}", "http_url_to_repo": f"https://{fixture.repository}.git",
        "namespace": {"id": fixture.namespace_id}, "visibility": "public",
    }

    def public_metadata(request):
        assert str(request.url) == "https://gitlab.com/api/v4/projects/123"
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={**project, **drift})

    original_client = httpx.Client

    def client(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return original_client(transport=httpx.MockTransport(public_metadata), **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    if drift:
        with pytest.raises(ValueError, match="no longer matches"):
            approval.verify_project(fixture)
    else:
        approval.verify_project(fixture)


def test_gitlab_status_is_separate_from_the_always_on_contracts():
    workflow = Path(".github/workflows/scanner-live-contracts.yml").read_text()
    env, jobs = workflow.split("\njobs:\n", 1)
    core, approval_and_live = jobs.split("\n  gitlab-fixture-approval:", 1)
    assert core.startswith("  pinned-binary-integration:")
    assert "\n    if:" not in core and "\n    needs:" not in core
    assert "NICO_LIVE_SCANNER_CONTRACTS: '1'" in core
    assert "NICO_LIVE_GITLAB_SCANNER_CONTRACT" not in core + env
    live = approval_and_live.split("\n  approved-gitlab-integration:", 1)[1]
    assert "\n    needs: gitlab-fixture-approval\n" in live
    assert "\n    if: needs.gitlab-fixture-approval.outputs.state == 'approved'\n" in live
    assert "NICO_LIVE_GITLAB_SCANNER_CONTRACT: '1'" in live
    assert "::test_real_gitlab_checkout_and_scanners_use_complete_immutable_ancestry" in live
