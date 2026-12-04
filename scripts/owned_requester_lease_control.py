"""Disposable owned-fixture lease checks. No external worker is dispatched."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

from nico.assessment_worker_jobs import JobConflict, JobIdentity, JobLimits, WorkerJobs
from nico.assessment_worker_receipts import canonical_bytes
from nico.self_serve_candidate import native_worker_authority
from scripts.owned_requester_cpp_source import FIXTURES, owned_qualification_settings

HOSTED_DATABASE = "postgresql://nico:nico@127.0.0.1:5432/nico"


def disposable_database(environ):
    """The existing hosted service, or an explicitly owned local test socket."""
    import os
    import tempfile

    if environ.get("NICO_TEST_DATABASE_URL") == HOSTED_DATABASE:
        return HOSTED_DATABASE
    root = Path(environ.get("NICO_OWNED_NATIVE_TEST_INSTANCE", ""))
    base = Path(tempfile.gettempdir()).resolve()
    if (not root.is_absolute() or root.resolve() != root or root.parent != base
            or not root.name.startswith("nico-native-pg-") or root.stat().st_uid != os.getuid()
            or root.stat().st_mode & 0o077):
        raise ValueError("owned_native_disposable_database_required")
    if (root / "socket/.s.PGSQL.5432").is_socket():
        return "postgresql://nico@/postgres?host=" + quote(str(root / "socket"), safe="")
    # Some test sandboxes permit private loopback only. Check the postmaster
    # record is from this temporary cluster before using its ephemeral port.
    pid = (root / "data/postmaster.pid").read_text().splitlines()
    port = int((root / "port").read_text())
    assert pid[1] == str(root / "data") and pid[3] == str(port) and pid[5] == "127.0.0.1"
    assert 1024 <= port <= 65535
    password = quote((root / "password").read_text(), safe="")
    return f"postgresql://nico:{password}@127.0.0.1:{port}/postgres"


def claim_owned_fixture(adapter, scope, contract, revision, release, *, authorized):
    """Claim the fixture's actual one-attempt job; reserve transport locally, never send."""
    contract_sha = sha256(canonical_bytes(contract)).hexdigest()
    identity = JobIdentity(scope["customer_id"], scope["project_id"], scope["run_id"],
                           "owned-lease-" + scope["run_id"], scope["repository"], revision, contract_sha, release)
    fixture, = [f for f in FIXTURES.values() if f.commit == revision]
    assert contract["configuration"]["expected_tree_sha"] == fixture.tree
    jobs = WorkerJobs(adapter)
    scan = dict(scope, scan_id=identity.scan_id, snapshot_commit_sha=revision, status="queued",
                worker_job_id=identity.job_id, provider_access_mode="anonymous_public", provider_credential_used=False)
    initial = jobs.enqueue(identity, JobLimits(**contract["limits"]), contract=contract, scan=scan)
    assert initial["status"] == "queued" and initial["attempts"] == 0 and not initial.get("dispatch")
    # A lost stage response cannot commission a second worker on another release.
    changed = replace(identity, release_revision=("b" if release[0] != "b" else "a") * 40,
                      scan_id="owned-replacement-" + scope["run_id"])
    try:
        jobs.enqueue(changed, JobLimits(**contract["limits"]), contract=contract,
                     scan={**scan, "scan_id": changed.scan_id, "worker_job_id": changed.job_id})
    except JobConflict as exc:
        assert str(exc) == "requester_existing_scan_reconciliation_required"
    else:
        raise AssertionError("second worker lineage accepted")
    assert jobs.get(changed) is None
    nonce = jobs.reserve_dispatch(identity, "BoneManTGRM/NICO", repository_id="123456")
    assert nonce and jobs.reserve_dispatch(identity, "BoneManTGRM/NICO", repository_id="123456") is None
    # The qualification owns a local worker. Its synthetic dispatch acknowledgement
    # and lease live only in the disposable database, without an external request.
    jobs.finish_dispatch(identity, nonce, "accepted", run_id=12345678)
    settings = owned_qualification_settings(release, contract)
    with patch.object(native_worker_authority, "environ", settings):
        worker = "github:123456:12345678:1"
        nonce = sha256((identity.job_id + worker).encode()).hexdigest()
        kwargs = {"claim_nonce": nonce, "requester_authorized": SimpleNamespace(require=authorized)}
        claimed = jobs.claim(identity, worker, **kwargs)
        assert claimed and claimed["attempts"] == 1 and claimed["status"] == "running"
        # A lost claim acknowledgement must resolve to the same lease, never dispatch again.
        assert jobs.claim(identity, worker, **kwargs) == claimed
    return jobs, identity, claimed


def expire_owned_fixture(adapter, scope, contract, revision, release, *, authorized):
    jobs, identity, claimed = claim_owned_fixture(adapter, scope, contract, revision, release, authorized=authorized)
    # Advance only this explicitly owned test job, conditional on its live lease and attempt.
    with adapter._connect() as db:
        updated = db.execute(
            "UPDATE client_jobs SET payload=jsonb_set(payload, '{lease_until_epoch}', '0'::jsonb) "
            "WHERE job_id=%s AND customer_id=%s AND project_id=%s AND payload->>'status'='running' "
            "AND payload->>'lease_id'=%s AND payload->>'attempts'='1'",
            (identity.job_id, identity.customer_id, identity.project_id, claimed["lease_id"]))
        assert updated.rowcount == 1
    def reject_stale_publication(*args):
        raise AssertionError("stale worker reached publisher")

    for action in (
        lambda: jobs.heartbeat(identity, claimed["lease_id"], worker_id=claimed["worker_id"]),
        lambda: jobs.complete(identity, claimed["lease_id"], "1" * 64, worker_id=claimed["worker_id"],
                              publish=reject_stale_publication),
    ):
        try:
            action()
        except JobConflict as exc:
            assert str(exc) == "worker_job_lease_conflict"
        else:
            raise AssertionError("expired fixture lease accepted")
    recovered = WorkerJobs(adapter)
    final = recovered.poll(identity)
    assert final["status"] == "failed" and final["failure_code"] == "attempt_budget_exhausted"
    assert not final["receipt_sha256"] and not final.get("native_artifacts")
    assert recovered.reserve_dispatch(identity, scope["repository"]) is None
    assert recovered.claim(identity, "replacement-owned-worker") is None
    assert recovered.poll(identity) == final and final["dispatch"] == claimed["dispatch"]
    with adapter._connect() as db:
        rows = db.execute("SELECT job_id FROM client_jobs WHERE customer_id=%s AND project_id=%s "
                          "AND payload->'identity'->>'run_id'=%s AND payload->>'workflow'=%s",
                          (identity.customer_id, identity.project_id, identity.run_id, final["workflow"])).fetchall()
        assert rows == [{"job_id": identity.job_id}]
    return {"claim_attempts": final["attempts"], "dispatch_reservations": len(rows),
            "stale_publication_denied": True, "recovery_redispatch_denied": True}
