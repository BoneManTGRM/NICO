"""Serial publication replay with the same local SQL test adapter as requester recovery."""
import json

import pytest

from nico import assessment_worker_receipts as receipts
from nico.assessment_worker_jobs import JobConflict, JobLimits, WorkerJobs
from nico.scanner_raw_artifact_storage_v1 import ScannerArtifactStore
from tests.test_cpp_configure_first_execution import incomplete_receipt
from tests.test_requester_native_enqueue import rows


@pytest.mark.parametrize("change", [None, "tenant", "status", "payload_scan", "lost_update", "later_artifact"])
def test_receipt_completion_requires_the_same_locked_scan_and_evidence(rows, monkeypatch, change):
    adapter, connection = rows
    store = ScannerArtifactStore(adapter._connect, dialect="sqlite")
    store.ensure_schema()
    monkeypatch.setattr(receipts, "ScannerArtifactStore", lambda _: store)
    identity, contract, receipt = incomplete_receipt(runtime=True)
    jobs = WorkerJobs(adapter)
    scan = dict(scan_id=identity.scan_id, worker_job_id=identity.job_id, customer_id=identity.customer_id,
                project_id=identity.project_id, run_id=identity.run_id, repository=identity.repository_id,
                snapshot_commit_sha=identity.revision, tools_requested=["cppcheck"], status="queued",
                provider_access_mode="anonymous_public", provider_credential_used=False)
    jobs.enqueue(identity, JobLimits(**contract["limits"]), contract=contract, scan=scan)
    job = jobs.claim(identity, receipt["worker_id"])
    receipt["lease_id"] = job["lease_id"]
    job["native_artifacts"] = receipt["native"]["artifacts"]
    with connection:
        connection.execute("UPDATE client_jobs SET payload=?", (json.dumps(job),))
        if change == "tenant":
            connection.execute("UPDATE scanner_runs SET customer_id='other'")
        elif change == "status":
            connection.execute("UPDATE scanner_runs SET status='cancelled'")
        elif change == "payload_scan":
            connection.execute("UPDATE scanner_runs SET payload=json_set(payload, '$.scan_id', 'other')")
        elif change == "lost_update":
            connection.execute("CREATE TRIGGER no_scan_change BEFORE UPDATE ON scanner_runs BEGIN SELECT RAISE(IGNORE); END")
        elif change == "later_artifact":
            complete = jobs.complete

            def moved(*args, **kwargs):
                with connection:
                    connection.execute("UPDATE client_jobs SET payload=json_set(payload, '$.native_artifacts.later', 1)")
                return complete(*args, **kwargs)

            monkeypatch.setattr(jobs, "complete", moved)

    args = jobs, identity, receipt["lease_id"], receipt["worker_id"], receipt
    if change is None:
        done = receipts.publish_receipt(*args)
        assert done["status"] == "completed" and receipts.publish_receipt(*args) == done
        retained = connection.execute("SELECT payload FROM scanner_runs").fetchone()["payload"]
        assert retained["receipt_sha256"] == done["receipt_sha256"]
        assert retained["scanner_results"][0]["completed"] is False
    else:
        with pytest.raises(JobConflict):
            receipts.publish_receipt(*args)
        assert jobs.get(identity)["status"] == "running"
        assert connection.execute("SELECT artifact_id FROM scanner_raw_artifacts").fetchall() == []
