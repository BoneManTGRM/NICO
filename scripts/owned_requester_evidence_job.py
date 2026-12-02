"""One CI-only owned NICO assessment, with no GitHub sign-in or delivery grants."""
from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import time

from scripts.owned_requester_proof_preflight import FIXTURE, commissioned_source, verify


def proof(sha: str, tree: str) -> None:
    import psycopg
    from fastapi import Request

    # Reject environment-supplied libpq connection overrides before importing NICO.
    if any(key.startswith("PG") for key in os.environ):
        raise ValueError("owned_requester_proof_connection_override")
    # Reuse deployed analyzer wrappers and production capability implementations.
    from nico.self_serve_candidate.github_requester_standing import Standing
    from nico.self_serve_candidate.ordinary_intake import accept_ordinary_request
    from nico.self_serve_candidate.pending_intake import PendingIntake
    from nico.self_serve_candidate.run_identity import new_requester_run_id
    from scripts.owned_requester_evidence_assertions import assert_same_assessment_and_seals

    run_number = os.environ.get("GITHUB_RUN_ID", "")
    if os.environ.get("NICO_COMMISSIONED_OWNED_REQUESTER_PROOF") != "1" or not re.fullmatch(r"[1-9][0-9]{0,19}", run_number):
        raise ValueError("owned_requester_proof_not_commissioned")
    # Refuse reuse of any existing assessment schema or scanner store containing runs.
    with psycopg.connect(FIXTURE, options="-c default_transaction_read_only=on") as db:
        for table in ("nico_comprehensive_runs", "nico_comprehensive_intake_reservations", "scanner_runs"):
            present = db.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]
            if present:
                from psycopg import sql

                if db.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))).fetchone():
                    raise ValueError("owned_requester_proof_store_not_empty")

    # Use the app whose production bootstrap installed the actual providers.
    # Nothing serves this ASGI app or invokes its OAuth endpoints in the proof.
    from nico.api.specialist_ship_ready_bootstrap import app
    from nico.storage import STORE, PostgresAdapter

    runtime = getattr(app.state, "comprehensive_runtime", {})
    capabilities = getattr(app.state, "nico_comprehensive_capability_provider_status", {})
    controller = getattr(app.state, "comprehensive_api_controller", None)
    if (controller is None or runtime.get("configured") is not True
            or runtime.get("persistence_adapter") != "postgres"
            or capabilities.get("missing_capabilities") != []
            or not isinstance(STORE.adapter, PostgresAdapter)
            or not STORE.persistence_available or STORE.adapter.database_url != FIXTURE):
        raise ValueError("owned_requester_proof_production_composition_unavailable")
    service = controller._service
    # Both storage adapters must resolve to the same database as the verified
    # direct connection. Compare database and server identity before admission.
    fingerprint = """SELECT ARRAY[current_database()::text, current_user::text,
                                   inet_server_addr()::text, inet_server_port()::text,
                                   pg_postmaster_start_time()::text] AS identity"""
    with psycopg.connect(FIXTURE, options="-c default_transaction_read_only=on") as direct:
        expected = direct.execute(fingerprint).fetchone()[0]
    with service._store._connection() as db:
        if db.execute(fingerprint).fetchone()[0] != expected:
            raise ValueError("owned_requester_proof_reservation_database_mismatch")
    with STORE.adapter._connect() as db:
        if db.execute(fingerprint).fetchone()["identity"] != expected:
            raise ValueError("owned_requester_proof_scanner_database_mismatch")

    source = commissioned_source()
    # This disposable principal is not evidence of a real actor's standing.
    request = Request({
        "type": "http", "method": "POST", "scheme": "https", "path": "/",
        "headers": [], "query_string": b"", "server": ("nico.front.test", 443), "app": app,
    })
    intent = sha256(f"owned-nico-ci:{run_number}:{sha}:{tree}:{source.repository_id}:{source.commit}:{source.tree}".encode("ascii")).digest()
    run_id = new_requester_run_id(intent)
    intake = PendingIntake(source.repository, "NICO CI proof principal", True, "owned-ci-proof-v1")
    identity = Standing(1, 1, 1, int(source.repository_id))

    def submit() -> str:
        return accept_ordinary_request(
            request, run_id=run_id, authority=identity, source_commit=source.commit, intake=intake,
        )

    if submit() != run_id:
        raise ValueError("owned_requester_proof_admission_wrong_run")
    first = service.load_public_intake(run_id)
    if not first or first["status"] != "accepted" or first["accepted_commit_sha"] != source.commit:
        raise ValueError("owned_requester_proof_admission_unconfirmed")
    if submit() != run_id:
        raise ValueError("owned_requester_proof_retry_changed_run")
    retry = service.load_public_intake(run_id)
    if not retry or retry["request_sha256"] != first["request_sha256"]:
        raise ValueError("owned_requester_proof_retry_changed_reservation")

    # The standard continuation already starts the normal scanner. Do not call
    # the standalone scanner starter here or wait on a second job.
    deadline = time.monotonic() + 32 * 60
    while time.monotonic() < deadline:
        record = service._store.load_without_maintenance(run_id)
        if record.get("terminal"):
            assert_same_assessment_and_seals(run_id, first["request_sha256"], source.commit, source.tree)
            return
        time.sleep(3)
    raise TimeoutError("owned_requester_proof_did_not_finish")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", required=True, type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tree", required=True)
    args = parser.parse_args()
    try:
        verify(args.checkout, args.sha, args.tree)
    except Exception:
        raise SystemExit("Owned requester job preflight failed") from None
    safe_stdout = os.dup(1)
    try:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        try:
            proof(args.sha, args.tree)
        except Exception:
            os.write(safe_stdout, b"Owned requester evidence job did not qualify\n")
            raise SystemExit(1) from None
        os.write(safe_stdout, b"One owned assessment and both unpublished PDF seals qualified\n")
    finally:
        os.close(safe_stdout)


if __name__ == "__main__":
    main()
