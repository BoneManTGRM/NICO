"""Queue acknowledgment recovery on the existing disposable PostgreSQL fixture."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.test_requester_worker_recovery import POSTGRES, _connect, workers


def test_scanner_queue_ack_loss_claims_one_execution_for_the_same_scope(workers):
    assert POSTGRES, "The queue recovery contract requires the disposable PostgreSQL fixture"
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb

    from nico.self_serve_candidate import scanner_dispatch as dispatch
    from nico.storage import POSTGRES_SCHEMA, PostgresAdapter

    class OwnedAdapter(PostgresAdapter):
        def __init__(self):
            self._jsonb = Jsonb

        def _connect(self):
            connection = _connect(workers.path)
            connection.row_factory = dict_row
            return connection

    adapter = OwnedAdapter()
    with adapter._connect() as database:
        database.execute(POSTGRES_SCHEMA)

    from tests.test_self_serve_report_issuance import owned_source_stages

    request_hash = "sha256:" + "7" * 64
    initial = dict(run_id="comprun_5251" + "0" * 28, repository="owned/fixture",
                   customer_id="github-user-12", project_id="github-repository-78", snapshot_id="fixture-snapshot", snapshot_commit_sha="8" * 40,
                   provider_access_mode="anonymous_public", provider_credential_used=False,
                   authorized_by="owner", authorization_scope="owned fixture", tools_requested=["nico-static"],
                   status="queued")
    stages = owned_source_stages({**initial, "commit_sha": initial["snapshot_commit_sha"]})
    initial["requester_source"] = stages["immutable_repository_snapshot"]["snapshot"]["requester_source"]
    pending = dispatch.reserve(adapter, initial, request_hash)
    assert dispatch.reserve(adapter, initial, request_hash) == pending
    assert pending["requester_execution"] == "pending"
    seen = []

    def record(scan, _, *, execution_record):
        assert execution_record["requester_execution"] == "started"
        seen.append((scan, execution_record["requester_execution_started_at"]))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: dispatch.start_pending(adapter, pending, {}, record), range(8)))
    started = dispatch.reserve(adapter, initial, request_hash)
    assert seen == [(started["scan_id"], started["requester_execution_started_at"])]
    assert started["status"] == "running"
    with pytest.raises(ValueError, match="binding_mismatch"):
        dispatch.reserve(adapter, {**initial, "repository": "changed/source"}, request_hash)
    with pytest.raises(ValueError, match="reconciliation_required"):
        dispatch.reserve(adapter, initial, "sha256:" + "9" * 64)
