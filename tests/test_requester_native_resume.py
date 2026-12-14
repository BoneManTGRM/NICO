"""A rotated browser session may pause a native job, never authorize it."""
from contextlib import closing
from functools import partial
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from nico.self_serve_candidate.native_worker_authority import NativeSessionUnavailable, NativeWorkerAuthority
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA, SqlRequesterPrefill
from nico.self_serve_candidate.provider_download import RepositoryScope, VerifiedSession
from nico.self_serve_candidate.report_store import BoundRun
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.requester_reports import RequesterReports
from tests.test_self_serve_requester_handoff import APP, COMMIT, INSTALLATION, OWNER, REPOSITORY, SyntheticGitHub


@pytest.mark.parametrize("rotation", ["before_check", "during_check"])
def test_worker_with_stale_locator_requires_same_run_sign_in(tmp_path, monkeypatch, rotation):
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_ENABLED", "requester-ctest-v1")
    monkeypatch.setenv("NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED", "1")
    run_id = "comprun_5251" + "1" * 28
    run = BoundRun(run_id, OWNER, RepositoryScope(REPOSITORY, INSTALLATION, APP), "Example/Project",
                   COMMIT, "sha256:" + "1" * 64, 2, "2" * 64, "running", False)
    scope = (run_id, run.repository, COMMIT, f"github-user-{OWNER}", f"github-repository-{REPOSITORY}")
    policy = SimpleNamespace(commit_sha=COMMIT, recipient_actor_id=OWNER, allows_pinned_request=Mock(return_value=True))
    github = SyntheticGitHub()
    connect = partial(sqlite3.connect, tmp_path / "sessions.sqlite")
    with closing(connect()) as conn:
        conn.execute(SQLITE_SCHEMA)
    sessions = SqlRequesterPrefill(connect, dialect="sqlite", clock=lambda: 1)

    def provider(request):
        if rotation == "during_check" and request.url.path == "/user":
            sessions.revoke_session(stale)
        return github(request)

    reports = RequesterReports(SimpleNamespace(bound_run=Mock(return_value=run)), pinned_scope=policy,
                               client_factory=lambda: httpx.Client(transport=httpx.MockTransport(provider)))
    handoff = OrdinaryRequesterHandoff(resolve_target=None, accept=None, store=sessions, clock=lambda: 1,
                                      key=b"k" * 32, reports=reports, pinned_scope=policy)
    worker = NativeWorkerAuthority(handoff, policy)
    session = VerifiedSession(OWNER, github.tokens[OWNER])
    record = {"run_id": run_id, "accepted": True, "locale": "en"}
    handoff._issue(session, record, "/assessment")
    stale = handoff.native_session_key(run_id, OWNER)
    # Rotation on a different serving process invalidates SQL without deleting
    # the token on this process, including during a provider round trip.
    if rotation == "before_check":
        sessions.revoke_session(stale)
    with pytest.raises(NativeSessionUnavailable):
        worker.require(*scope)
    assert worker(*scope) is False
    assert not reports.can_continue(run_id, current_session=partial(handoff._run_session, stale))
    handoff._issue(session, record, "/assessment")
    assert worker.require(*scope) is True
    github.revoked.add(OWNER)
    assert worker.require(*scope) is False
