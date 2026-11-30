"""A verified GitHub identity supplies no repository authority on another host."""

import httpx
import pytest

from nico.self_serve_candidate.github_target import resolve_target
from nico.self_serve_candidate.provider_download import VerifiedSession


@pytest.mark.parametrize("repository", [
    "https://gitlab.com/owned/subgroup/repo", "https://bitbucket.org/owned/repo",
    "https://dev.azure.com/owned/project/_git/repo", "https://owned.visualstudio.com/project/_git/repo",
    "https://gitea.example/owned/repo", "https://forgejo.example/owned/repo",
    "https://github.enterprise.example/owned/repo", "https://gitlab.example/owned/repo",
    "https://bitbucket.example/scm/owned/repo",
])
def test_github_session_does_not_request_or_authorize_a_different_repository_host(repository):
    def unexpected_request(request):
        pytest.fail("Cross-host requester input must be rejected before any provider call")
    with httpx.Client(transport=httpx.MockTransport(unexpected_request)) as client:
        assert resolve_target(client, VerifiedSession(123, "test-only"), app_id=456, repository=repository) is None
