"""Durable first execution of the existing ordinary scanner for a verified intake."""
import re

from nico.storage import PostgresAdapter

from .scanner_lineage import lock_requester_scan_lineage


_BINDING_FIELDS = (
    "scan_id", "run_id", "customer_id", "project_id", "repository", "snapshot_id", "snapshot_commit_sha",
    "provider_access_mode", "provider_credential_used", "authorized_by", "authorization_scope", "tools_requested",
    "requester_source", "requester_inventory",
)


def scan_id(request_hash: str) -> str:
    if not isinstance(request_hash, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", request_hash):
        raise ValueError("requester_scan_reservation_invalid")
    return "scan_snapshot_requester_" + request_hash.removeprefix("sha256:")


def accepted_repository(identity, reservation):
    """Read the repository ID from the accepted request, independently of scanner output."""
    bound = reservation["payload"]
    requester = bound["requester_binding"]
    repo_id = requester["repository_id"]
    actor_id = requester["actor_id"]
    if (reservation["status"] != "accepted" or bound.get("provider") != "github"
            or not re.fullmatch(r"[0-9a-f]{40}", identity["commit_sha"])
            or reservation["accepted_commit_sha"] != identity["commit_sha"]
            or requester["source_commit"] != identity["commit_sha"]
            or type(repo_id) is not int or not 0 < repo_id < 2**63
            or type(actor_id) is not int or not 0 < actor_id < 2**63
            or identity["project_id"] != f"github-repository-{repo_id}"
            or identity["customer_id"] != f"github-user-{actor_id}"
            or any(bound.get(key) != identity[key] for key in ("run_id", "repository", "customer_id", "project_id"))):
        raise ValueError("requester_reservation_source_mismatch")
    return repo_id


def reserve(adapter, job: dict, request_hash: str) -> dict:
    """Persist one scan identity even when an enqueue acknowledgement is lost."""
    if not isinstance(adapter, PostgresAdapter):
        raise ValueError("requester_scan_durable_store_required")
    job = {**job, "scan_id": scan_id(request_hash), "requester_execution": "pending"}
    with adapter._connect() as conn:
        lock_requester_scan_lineage(conn, job)
        # Older workers could enqueue a random row before returning its ID.
        # Never allocate a replacement for such an unacknowledged execution.
        legacy = conn.execute(
            """SELECT 1 FROM scanner_runs WHERE customer_id=%s AND project_id=%s
               AND payload->>'run_id'=%s AND scan_id<>%s LIMIT 1""",
            (job["customer_id"], job["project_id"], job["run_id"], job["scan_id"]),
        ).fetchone()
        if legacy is not None:
            raise ValueError("requester_existing_scan_reconciliation_required")
        conn.execute(
            """INSERT INTO scanner_runs (scan_id, customer_id, project_id, status, payload, created_at, updated_at)
               VALUES (%s,%s,%s,'queued',%s,clock_timestamp(),clock_timestamp()) ON CONFLICT (scan_id) DO NOTHING""",
            (job["scan_id"], job["customer_id"], job["project_id"], adapter._jsonb(job)),
        )
        row = conn.execute("SELECT status,payload FROM scanner_runs WHERE scan_id=%s", (job["scan_id"],)).fetchone()
    if (not row or row["status"] != row["payload"].get("status")
            or row["payload"].get("requester_execution") not in ("pending", "started")
            or any(row["payload"].get(key) != job[key] for key in _BINDING_FIELDS)):
        raise ValueError("requester_existing_scan_binding_mismatch")
    return row["payload"]


def start_pending(adapter, job: dict, payload: dict, execute) -> None:
    """Claim inside the scheduled thread. A failed thread launch leaves no claim."""
    with adapter._connect() as conn:
        row = conn.execute(
            """UPDATE scanner_runs SET status='running', updated_at=clock_timestamp(),
               payload=payload || jsonb_build_object('status','running','requester_execution','started',
                                                     'requester_execution_started_at',clock_timestamp())
               WHERE scan_id=%s AND customer_id=%s AND project_id=%s AND status='queued'
               AND payload->>'requester_execution'='pending' AND payload->>'run_id'=%s RETURNING payload""",
            (job["scan_id"], job["customer_id"], job["project_id"], job["run_id"]),
        ).fetchone()
    if row:
        execute(job["scan_id"], payload, execution_record=row["payload"])
