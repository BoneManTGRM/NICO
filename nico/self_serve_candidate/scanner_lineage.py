"""Serialize scanner admission for one accepted requester run."""
import hashlib
import json


def lock_requester_scan_lineage(conn, job: dict) -> None:
    identity = ["nico-requester-scan-lineage-v1", job["customer_id"], job["project_id"], job["run_id"]]
    digest = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
