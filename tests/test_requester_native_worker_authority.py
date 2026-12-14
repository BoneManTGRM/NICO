"""Benign synthetic requester controls. No network, job dispatch or assessed source."""
from dataclasses import replace
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nico.assessment_worker_jobs import JobConflict, WorkerJobs, _digest
from nico.assessment_cpp_configure_first_contract import SCHEMA_V4
from nico.assessment_cpp_production_selection import configure_first_contract
from nico.self_serve_candidate.native_worker_authority import NativeSessionUnavailable, NativeWorkerAuthority
from nico.assessment_cpp_release_binding import release_binding
from scripts.worker_protocol_fixture import identity
from tests.cpp_release_fixture import retrieval_settings

RUN = "comprun_5251" + "1" * 28
COMMIT = "a" * 40
SCOPE = (RUN, "owned/cmake", COMMIT, "github-user-12", "github-repository-78")
IMAGE = "sha256:" + "c" * 64


def bound_contract():
    return configure_first_contract(SCHEMA_V4, "8" * 40, IMAGE,
                                    worker_release=release_binding(os.environ, identity().release_revision))


@pytest.fixture
def control(monkeypatch):
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_ENABLED", "requester-ctest-v1")
    monkeypatch.setenv("NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED", "1")
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE", identity().release_revision)
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID", IMAGE)
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID", "1")
    monkeypatch.setenv("NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256", "9" * 64)
    for key, value in retrieval_settings(os.environ).items():
        monkeypatch.setenv(key, value)
    run = SimpleNamespace(run_id=RUN, repository=SCOPE[1], commit=COMMIT, actor_id=12,
                          scope=SimpleNamespace(repository_id=78), terminal=False, status="running")
    policy = SimpleNamespace(commit_sha=COMMIT, recipient_actor_id=12, allows_pinned_request=Mock(return_value=True))
    reports = SimpleNamespace(store=SimpleNamespace(bound_run=Mock(return_value=run)), _pinned_scope=policy,
                              can_continue=Mock(return_value=True))
    handoff = SimpleNamespace(reports=reports, _pinned_scope=policy, native_session_key=Mock(return_value=b"local"),
                              _run_session=Mock(return_value=object()))
    return NativeWorkerAuthority(handoff, policy)


def test_binds_the_durable_run_and_calls_shared_verifier(control):
    assert control(*SCOPE) is True
    args = control.handoff.reports.can_continue.call_args
    assert args.args == (RUN,)
    assert args.kwargs["expected"].run_id == RUN
    assert args.kwargs["current_session"](RUN) is control.handoff._run_session.return_value
    control.handoff._run_session.assert_called_once_with(b"local", RUN, require_accepted=False)
    control.handoff.reports.can_continue.return_value = False
    assert control(*SCOPE) is False


@pytest.mark.parametrize(("index", "wrong"), [(0, "comprun_5251" + "b"*28), (1, "owned/other"),
                                             (2, "b"*40), (3, "github-user-99"), (4, "github-repository-99")])
def test_wrong_worker_identity_never_checks_or_acquires_source(control, index, wrong):
    fields = list(SCOPE)
    fields[index] = wrong
    assert control(*fields) is False
    control.handoff.reports.can_continue.assert_not_called()


def test_missing_local_session_requires_same_run_resume(control):
    control.handoff.native_session_key.return_value = None
    with pytest.raises(NativeSessionUnavailable):
        control.require(*SCOPE)
    assert control(*SCOPE) is False
    control.handoff.native_session_key.return_value = b"fresh"
    assert control.require(*SCOPE) is True


def test_shared_verifier_dependency_and_mode_withdrawal_deny(control, monkeypatch):
    verifier = control.handoff.reports.can_continue
    del control.handoff.reports.can_continue
    assert control(*SCOPE) is False
    control.handoff.reports.can_continue = verifier
    control.policy.allows_pinned_request.return_value = False
    assert control(*SCOPE) is False
    control.policy.allows_pinned_request.return_value = True
    monkeypatch.delenv("NICO_CPP_CONFIGURE_FIRST_ENABLED")
    assert control(*SCOPE) is False
    verifier.assert_not_called()


def test_worker_rechecks_each_held_claim_under_lock_with_same_nonce(control):
    job = replace(identity(), run_id=RUN, repository_id=SCOPE[1], revision=COMMIT,
                  customer_id=SCOPE[3], project_id=SCOPE[4])
    raw = {"status": "queued", "deadline_epoch": 100, "attempts": 0, "limits": {"lease_seconds": 30, "max_attempts": 1}}
    raw["contract"] = bound_contract()
    job = replace(job, contract_sha256=_digest(raw["contract"]))
    state = SimpleNamespace(locked=False)
    worker = object.__new__(WorkerJobs)

    def change(expected, operation):
        assert expected == job
        state.locked = True
        try:
            return operation(raw, 10, None)[0]
        finally:
            state.locked = False

    def shared_at_lock(*args, **kwargs):
        assert state.locked
        return state.granted

    worker._change = change
    worker._now = lambda connection: 10
    control.handoff.reports.can_continue.side_effect = shared_at_lock
    kwargs = {"claim_nonce": "e"*64, "requester_authorized": control}
    state.granted = False
    with pytest.raises(JobConflict):
        worker.claim(job, "owned-worker", **kwargs)
    assert raw["attempts"] == 0 and raw["status"] == "queued"
    state.granted = True
    assert worker.claim(job, "owned-worker", **kwargs)["attempts"] == 1
    assert worker.claim(job, "owned-worker", **kwargs)["attempts"] == 1
    state.granted = False
    with pytest.raises(JobConflict):
        worker.claim(job, "owned-worker", **kwargs)
    assert raw["attempts"] == 1
    state.granted = True
    raw["contract"]["configuration"]["schema"] = "nico.cpp-configure-first-contract.v3"
    with pytest.raises(JobConflict, match="qualification_required"):
        worker.claim(job, "owned-worker", **kwargs)


def test_only_explicit_unclaimed_wait_retries_on_same_job_within_immutable_deadline(monkeypatch):
    from nico import assessment_worker_consumer as consumer
    clock = [0]
    monkeypatch.setattr(consumer.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(consumer.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    transport = Mock()
    pending = consumer._UnclaimedRequesterJob
    transport.post.side_effect = [pending(50), pending(100), pending(40), {"job_id": "same"}]
    assert consumer._claim_after_authorization(transport) == {"job_id": "same"}
    assert clock == [15]
    assert [c.args for c in transport.post.call_args_list] == [("claim", {})] * 4
    assert [c.kwargs.get("deadline") for c in transport.post.call_args_list] == [None, 50, 50, 50]
    transport.reset_mock()
    transport.post.side_effect = [pending(7), pending(100)]
    with pytest.raises(ValueError, match="worker_local_deadline"):
        consumer._claim_after_authorization(transport)
    assert clock == [22] and transport.post.call_count == 2
    transport.post.side_effect = ValueError("worker_http_rejected")
    with pytest.raises(ValueError, match="worker_http_rejected"):
        consumer._claim_after_authorization(transport)
    assert clock == [22] and transport.post.call_count == 3


def test_wait_receipt_requires_no_lease_and_zero_attempts(control):
    job = replace(identity(), run_id=RUN, repository_id=SCOPE[1], revision=COMMIT,
                  customer_id=SCOPE[3], project_id=SCOPE[4])
    row = {"status": "queued", "attempts": 0, "deadline_epoch": 185, "limits": {"wall_seconds": 200}}
    row["contract"] = bound_contract()
    job = replace(job, contract_sha256=_digest(row["contract"]))
    worker = object.__new__(WorkerJobs)
    worker._change = lambda _, operation: operation(row, 100, None)
    worker._now = lambda _: 103
    control.handoff.native_session_key.return_value = None
    with pytest.raises(NativeSessionUnavailable) as waiting:
        worker.claim(job, "owned-worker", requester_authorized=control)
    assert waiting.value.args == (82,)
    row.update(status="running", attempts=1)
    with pytest.raises(JobConflict):
        worker.claim(job, "owned-worker", requester_authorized=control)


def test_prefix_collision_preserves_canonical_manual_work_and_rejects_private_or_unknown(control):
    from nico.self_serve_candidate.native_worker_authority import require_requester_claim
    job = replace(identity(), run_id=RUN)
    connection = Mock()
    result = connection.execute.return_value
    result.fetchone.return_value = {"intake_run": None}
    require_requester_claim(job, None, connection, control)
    assert connection.execute.call_args.args[1] == (RUN, job.repository_id, job.revision, job.customer_id, job.project_id)
    result.fetchone.return_value = None
    with pytest.raises(JobConflict):
        require_requester_claim(job, None, connection, control)
    result.fetchone.return_value = {"intake_run": RUN, "status": "accepted", "accepted_commit_sha": job.revision,
                                    "payload": {"requester_binding": {}}}
    with pytest.raises(JobConflict):
        require_requester_claim(job, None, connection, control)


@pytest.mark.parametrize(("code", "seconds", "expected"), [(425, "45", "wait"), (403, "45", "deny"),
                                                          (425, "0", "deny"), (425, "99999", "deny")])
def test_transport_accepts_wait_only_from_bounded_unclaimed_claim(code, seconds, expected):
    from nico.assessment_worker_consumer import WorkerTransport, _UnclaimedRequesterJob
    job = identity()
    session = Mock()
    session.post.return_value.status_code = code
    session.post.return_value.headers = {"Retry-After": "5", "X-NICO-Unclaimed-Seconds": seconds}
    worker = WorkerTransport("https://owned.example.invalid", job.job_id, job.release_revision,
                             lambda: "synthetic", session=session)
    if expected == "wait":
        with pytest.raises(_UnclaimedRequesterJob) as waited:
            worker._post_inline("claim", {})
        assert waited.value.args == (45,)
    else:
        with pytest.raises(ValueError, match="worker_http_rejected"):
            worker._post_inline("claim", {})
    assert session.post.call_count == 1


@pytest.mark.parametrize(("setting", "value"), [
    ("NICO_CPP_CONFIGURE_FIRST_ENABLED", "1"),
    ("NICO_CPP_CONFIGURE_FIRST_ENABLED", ""),
    ("NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE", "d" * 40),
    ("NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID", "2"),
    ("NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256", "b" * 64),
    ("NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID", "sha256:" + "d" * 64),
    ("NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED", "0"),
])
def test_all_claim_checkers_enforce_release_mode_and_image(control, monkeypatch, setting, value):
    from nico.self_serve_candidate.native_worker_authority import require_requester_claim
    contract = bound_contract()
    job = replace(identity(), run_id=RUN, repository_id=SCOPE[1], revision=COMMIT, customer_id=SCOPE[3],
                  project_id=SCOPE[4], contract_sha256=_digest(contract))
    verifier = SimpleNamespace(require=Mock(return_value=True))
    require_requester_claim(job, contract, None, verifier)
    verifier.require.assert_called_once()
    verifier.require.reset_mock()
    monkeypatch.setenv(setting, value)
    # Even an internally consistent replacement pin cannot take over a queued job.
    for key, updated in retrieval_settings(os.environ).items():
        monkeypatch.setenv(key, updated)
    with pytest.raises(JobConflict, match="qualification_required"):
        require_requester_claim(job, contract, None, verifier)
    verifier.require.assert_not_called()
