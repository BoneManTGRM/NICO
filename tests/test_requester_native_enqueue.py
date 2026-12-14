"""Replay an interrupted native enqueue locally. PostgreSQL owns concurrent locking."""
import json
import sqlite3

import pytest

from nico.assessment_cpp_integration import enqueue_cpp_child
from nico.assessment_worker_jobs import JobConflict, JobIdentity, WorkerJobs
from nico.comprehensive_run_store import ComprehensiveRunStore, _public_intake_payload_sha256
from nico.storage import POSTGRES_SCHEMA, PostgresAdapter
from scripts.owned_requester_cpp_source import IMAGE_CONFIG, _contract

RUN = "comprun_5251" + "1" * 28
PARENT = dict(customer_id="github-user-12", project_id="github-repository-78", run_id=RUN,
              repository="Example/Project", snapshot_commit_sha="b" * 40, snapshot_id="snapshot_owned",
              provider_access_mode="anonymous_public", provider_credential_used=False,
              status="queued", tools_requested=["bandit"])


class _LocalRows(sqlite3.Connection):
    """Use the product queries for serial replay, excluding PostgreSQL-only syntax."""
    def execute(self, sql, parameters=()):
        return super().execute(sql.replace("%s", "?").replace(" FOR UPDATE", ""), parameters)


@pytest.fixture
def rows(monkeypatch, tmp_path):
    path = tmp_path / "replay.db"
    store = ComprehensiveRunStore(lambda: sqlite3.connect(path), dialect="sqlite")
    store.ensure_schema()
    payload = {**PARENT, "provider": "github", "requester_binding": {
        "actor_id": 12, "app_id": 56, "installation_id": 34, "repository_id": 78,
        "source_commit": PARENT["snapshot_commit_sha"], "request_sha256": "sha256:" + "9" * 64}}
    lease = store.reserve_public_intake(run_id=RUN, request_sha256=_public_intake_payload_sha256(payload),
                                        payload=payload, updated_at="2026-01-01T00:00:00Z")
    assert store.complete_public_intake(run_id=RUN, lease_id=lease["lease_id"], commit_sha=PARENT["snapshot_commit_sha"],
                                        updated_at="2026-01-01T00:00:01Z")
    connection = sqlite3.connect(path, factory=_LocalRows)
    connection.executescript(POSTGRES_SCHEMA)
    connection.create_function("clock_timestamp", 0, lambda: 10)
    connection.row_factory = lambda cursor, row: {
        column[0]: json.loads(value) if column[0] == "payload" else value
        for column, value in zip(cursor.description, row)
    }
    adapter = object.__new__(PostgresAdapter)
    adapter._connect = lambda: connection
    adapter._jsonb = json.dumps
    adapter._query = lambda sql, params: connection.execute(sql, params).fetchall()
    monkeypatch.setattr(WorkerJobs, "_now", staticmethod(lambda _: 10))
    monkeypatch.setattr("nico.github_actions_proof_auth_v1.expected_release_sha", lambda: "e" * 40)
    monkeypatch.setattr("nico.assessment_worker_dispatch.dispatch_if_enabled", lambda *_: None)
    try:
        yield adapter, connection
    finally:
        connection.close()


@pytest.mark.parametrize("change", ["release", "contract", "snapshot_id", "tools_requested"])
def test_lost_stage_save_cannot_fork_requester_job(rows, monkeypatch, change):
    adapter, connection = rows
    contract = _contract(IMAGE_CONFIG)
    parent, created = enqueue_cpp_child(PARENT, contract, adapter)
    assert created
    job = connection.execute("SELECT payload FROM client_jobs").fetchone()["payload"]
    job["dispatch"] = {"state": "unknown"}
    job["deadline_epoch"] -= 1
    connection.execute("UPDATE client_jobs SET payload=?", (json.dumps(job),))
    connection.commit()
    assert enqueue_cpp_child(PARENT, contract, adapter) == (parent, False)
    retry = PARENT.copy()
    if change == "release":
        monkeypatch.setattr("nico.github_actions_proof_auth_v1.expected_release_sha", lambda: "f" * 40)
    elif change == "contract":
        contract = _contract("sha256:" + "1" * 64)
    else:
        retry[change] = "different" if change == "snapshot_id" else ["bandit", "semgrep"]
    with pytest.raises(JobConflict, match="worker_requester_job_conflict"):
        enqueue_cpp_child(retry, contract, adapter)
    assert connection.execute("SELECT payload FROM client_jobs").fetchall() == [{"payload": job}]
    assert len(connection.execute("SELECT scan_id FROM scanner_runs").fetchall()) == 2


def test_requester_reservation_required_but_prefix_collision_is_still_ordinary(rows):
    adapter, connection = rows
    connection.execute("UPDATE nico_comprehensive_intake_reservations SET status='acquiring'")
    connection.commit()
    with pytest.raises(JobConflict, match="worker_requester_reservation_required"):
        enqueue_cpp_child(PARENT, _contract(IMAGE_CONFIG), adapter)
    ordinary = dict(PARENT, customer_id="tenant", project_id="project")
    assert enqueue_cpp_child(ordinary, _contract(IMAGE_CONFIG), adapter)[1]


@pytest.mark.parametrize("change", ["none", "unpinned", "snapshot", "tree", "credentials", "scope", "missing_parent",
                                    "unverified", "missing_child", "missing_job", "contradictory_access",
                                    "status_column", "cancelled_child", "missing_job_scope"])
def test_missing_selection_after_enqueue_never_starts_an_ordinary_duplicate(rows, monkeypatch, change):
    from fastapi import FastAPI
    from nico import comprehensive_native_providers as native
    from nico.storage import STORE
    from scripts.owned_requester_cpp_source import FIXTURE_TREE

    adapter, connection = rows
    parent, _ = enqueue_cpp_child(PARENT, _contract(IMAGE_CONFIG), adapter)
    app = FastAPI()
    app.state.requester_pinned_scope = object()
    monkeypatch.setattr(STORE, "adapter", adapter)
    monkeypatch.delenv("NICO_CPP_CONFIGURE_FIRST_ENABLED", raising=False)
    monkeypatch.setattr(native, "start_snapshot_scan", lambda *_args, **_kwargs: pytest.fail("duplicate scan"))
    monkeypatch.setattr(native, "get_scan", lambda scan_id: adapter.get("scanner_runs", scan_id))
    snapshot = dict(status="attached", repository=PARENT["repository"], commit_sha=PARENT["snapshot_commit_sha"],
                    snapshot_id=PARENT["snapshot_id"], tree_sha=FIXTURE_TREE, provider="github",
                    access_mode="anonymous_public", credential_used=False, exact_commit_verified=True)
    context = dict(PARENT, commit_sha=snapshot["commit_sha"], evidence_ledger_id="ledger",
                   prior_stage_results={"immutable_repository_snapshot": {"snapshot": snapshot}})
    if change == "snapshot":
        snapshot["snapshot_id"] = "different"
    elif change == "unpinned":
        app.state.requester_pinned_scope = None
        app.state.requester_handoff_enabled = True
    elif change == "tree":
        snapshot["tree_sha"] = "9" * 40
    elif change == "credentials":
        snapshot.update(access_mode="authenticated_read_only", credential_used=True)
    elif change == "scope":
        context["project_id"] = "github-repository-99"
    elif change == "missing_parent":
        connection.execute("DELETE FROM scanner_runs WHERE scan_id=?", (parent["scan_id"],))
    elif change == "missing_child":
        connection.execute("DELETE FROM scanner_runs WHERE scan_id<>?", (parent["scan_id"],))
    elif change == "missing_job":
        connection.execute("DELETE FROM client_jobs")
    elif change == "missing_job_scope":
        connection.execute("UPDATE client_jobs SET payload=json_remove(payload, '$.identity.project_id')")
    elif change == "status_column":
        connection.execute("UPDATE scanner_runs SET status='cancelled' WHERE scan_id<>?", (parent["scan_id"],))
    elif change == "cancelled_child":
        connection.execute("UPDATE scanner_runs SET status='cancelled', payload=json_set(payload, '$.status', 'cancelled') "
                           "WHERE scan_id<>?", (parent["scan_id"],))
    elif change == "unverified":
        snapshot["exact_commit_verified"] = False
    elif change == "contradictory_access":
        snapshot["provider_credential_used"] = True
    result = native.scanner_suite_provider(context, app=app)
    if change in ("none", "unpinned"):
        assert result["status"] == "running" and result["scan_id"] == parent["scan_id"]
    else:
        assert result["status"] == "blocked" and not result.get("scan_id")


def test_commissioned_ordinary_request_without_a_worker_keeps_normal_scanner(rows, monkeypatch):
    from fastapi import FastAPI
    from nico import comprehensive_native_providers as native
    from nico.storage import STORE

    adapter, _ = rows
    app = FastAPI()
    app.state.requester_handoff_enabled = True
    monkeypatch.setattr(STORE, "adapter", adapter)
    launches = []

    def start(payload):
        launches.append(payload)
        return {"status": "queued", "scan_id": "scan_ordinary"}

    monkeypatch.setattr(native, "start_snapshot_scan", start)
    snapshot = dict(status="attached", repository=PARENT["repository"], commit_sha=PARENT["snapshot_commit_sha"],
                    snapshot_id=PARENT["snapshot_id"], provider="github")
    context = dict(PARENT, commit_sha=snapshot["commit_sha"], evidence_ledger_id="ledger",
                   prior_stage_results={"immutable_repository_snapshot": {"snapshot": snapshot}})
    result = native.scanner_suite_provider(context, app=app)
    assert result["status"] == "running" and result["scan_id"] == "scan_ordinary"
    assert [request["run_id"] for request in launches] == [RUN]


@pytest.mark.parametrize("missing", ["parent", "child", "job", "both_scans"])
def test_retry_cannot_recreate_part_of_a_committed_requester_job(rows, monkeypatch, missing):
    adapter, connection = rows
    contract = _contract(IMAGE_CONFIG)
    parent, _ = enqueue_cpp_child(PARENT, contract, adapter)
    if missing == "parent":
        connection.execute("DELETE FROM scanner_runs WHERE scan_id=?", (parent["scan_id"],))
    elif missing == "child":
        connection.execute("DELETE FROM scanner_runs WHERE scan_id<>?", (parent["scan_id"],))
    elif missing == "both_scans":
        connection.execute("DELETE FROM scanner_runs")
    else:
        connection.execute("DELETE FROM client_jobs")
    connection.commit()

    def retained():
        return (connection.execute("SELECT * FROM client_jobs").fetchall(),
                connection.execute("SELECT * FROM scanner_runs ORDER BY scan_id").fetchall())

    before = retained()
    attempts = []
    monkeypatch.setattr("nico.assessment_worker_dispatch.dispatch_if_enabled", lambda *_: attempts.append(True))
    with pytest.raises(JobConflict):
        enqueue_cpp_child(PARENT, contract, adapter)
    assert not attempts and retained() == before


@pytest.mark.parametrize("drift", ["job_status", "child_status", "child_tenant", "parent_tenant"])
def test_worker_replay_rejects_disagreement_between_columns_and_retained_job(rows, monkeypatch, drift):
    adapter, connection = rows
    contract = _contract(IMAGE_CONFIG)
    parent, _ = enqueue_cpp_child(PARENT, contract, adapter)
    if drift == "job_status":
        connection.execute("UPDATE client_jobs SET status='cancelled'")
    elif drift == "child_status":
        connection.execute("UPDATE scanner_runs SET status='cancelled' WHERE scan_id<>?", (parent["scan_id"],))
    elif drift == "child_tenant":
        connection.execute("UPDATE scanner_runs SET customer_id='other' WHERE scan_id<>?", (parent["scan_id"],))
    else:
        connection.execute("UPDATE scanner_runs SET project_id='other' WHERE scan_id=?", (parent["scan_id"],))
    connection.commit()
    attempts = []
    monkeypatch.setattr("nico.assessment_worker_dispatch.dispatch_if_enabled", lambda *_: attempts.append(True))
    with pytest.raises(JobConflict):
        enqueue_cpp_child(PARENT, contract, adapter)
    assert not attempts


@pytest.mark.parametrize("fault", ["client_jobs", "scanner_runs", "cancelled_child"])
def test_dispatch_requires_both_rows_to_agree_and_commit(rows, fault):
    adapter, connection = rows
    parent, _ = enqueue_cpp_child(PARENT, _contract(IMAGE_CONFIG), adapter)
    identity = JobIdentity(**parent["cpp_worker_child"]["identity"])
    with connection:
        if fault == "cancelled_child":
            connection.execute("UPDATE scanner_runs SET status='cancelled', payload=json_set(payload, '$.status', 'cancelled') "
                               "WHERE scan_id=?", (identity.scan_id,))
        else:
            connection.execute(f"CREATE TRIGGER no_change BEFORE UPDATE ON {fault} BEGIN SELECT RAISE(IGNORE); END")
    jobs = WorkerJobs(adapter)
    with pytest.raises(JobConflict):
        jobs.reserve_dispatch(identity, "owned/repository")
    assert not jobs.get(identity).get("dispatch")
    child = adapter.get("scanner_runs", identity.scan_id)
    assert child["status"] == ("cancelled" if fault == "cancelled_child" else "queued")
