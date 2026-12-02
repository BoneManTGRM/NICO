"""Start only the normal scanner for an accepted, exact-source owned CI run."""
from __future__ import annotations

import argparse
from pathlib import Path

from scripts.owned_requester_proof_preflight import FIXTURE, commissioned_source, verify


def run_scanner(run_id: str, sha: str, tree: str) -> None:
    commissioned = commissioned_source()
    if (sha, tree) != (commissioned.commit, commissioned.tree):
        raise ValueError("owned_ordinary_source_pin_mismatch")
    import time

    import psycopg

    # Install the deployed analyzer and raw-capture bindings; do not start HTTP.
    from nico.api import specialist_ship_ready_bootstrap  # noqa: F401
    from nico.comprehensive_run_store import ComprehensiveRunStore
    from nico.self_serve_candidate.github_source_identity import source_verified
    from nico.self_serve_candidate.run_identity import is_requester_run_id
    from nico.self_serve_candidate.scanner_dispatch import scan_id
    from nico.snapshot_scanner_worker import REQUESTER_PARENT_ANALYZERS, start_snapshot_scan
    from nico.storage import STORE, PostgresAdapter

    if not is_requester_run_id(run_id) or not isinstance(STORE.adapter, PostgresAdapter):
        raise ValueError("owned_scanner_context_invalid")
    store = ComprehensiveRunStore(
        lambda: psycopg.connect(FIXTURE, options="-c default_transaction_read_only=on"),
        dialect="postgres",
    )
    record = store.load_without_maintenance(run_id)
    identity = record["identity"]
    if (identity["run_id"] != run_id or identity["repository"] != commissioned.repository
            or identity["project_id"] != f"github-repository-{commissioned.repository_id}"
            or identity["commit_sha"] != sha or not source_verified(record)):
        raise ValueError("owned_scanner_assessment_identity_invalid")
    snapshot = record["stage_results"]["immutable_repository_snapshot"]["snapshot"]
    source = snapshot["requester_source"]
    reservation = store.load_public_intake(run_id)
    if (source["tree_sha"] != tree or snapshot.get("provider_access_observed") is not True
            or not reservation or reservation["status"] != "accepted"
            or reservation["accepted_commit_sha"] != sha):
        raise ValueError("owned_scanner_source_not_accepted")
    payload = reservation["payload"]
    binding = payload["requester_binding"]
    if (type(binding["repository_id"]) is not int or binding["repository_id"] != int(commissioned.repository_id)
            or binding["source_commit"] != sha
            or any(payload[k] != identity[k] for k in ("run_id", "repository", "customer_id", "project_id"))):
        raise ValueError("owned_scanner_reservation_identity_invalid")

    reservation_hash = reservation["request_sha256"]
    expected = scan_id(reservation_hash)
    worker = start_snapshot_scan({
        "repository": commissioned.repository,
        "authorized": True,
        "customer_id": identity["customer_id"],
        "project_id": identity["project_id"],
        "run_id": run_id,
        "authorized_by": "comprehensive_native_provider",
        "authorization_scope": "authorized defensive repository assessment",
        "snapshot_id": snapshot["snapshot_id"],
        "snapshot_commit_sha": sha,
        "requester_source": source,
        "provider_access_mode": "anonymous_public",
        "provider_credential_used": False,
    }, requester_reservation=reservation_hash)
    if worker["scan_id"] != expected:
        raise ValueError("owned_scanner_started_unexpected_job")

    deadline = time.monotonic() + 25 * 60
    while time.monotonic() < deadline:
        row = STORE.get("scanner_runs", expected)
        if row and row.get("status") == "complete":
            if (row.get("requester_execution") != "started" or row.get("actual_commit_sha") != sha
                    or row.get("verified_checkout_source") != source
                    or sorted(row.get("tools_requested", [])) != sorted(REQUESTER_PARENT_ANALYZERS)):
                raise ValueError("owned_scanner_receipt_mismatch")
            return
        if row and row.get("status") not in {"queued", "running"}:
            raise ValueError("owned_scanner_did_not_complete")
        time.sleep(3)
    raise TimeoutError("owned_scanner_deadline")


def main() -> None:
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", required=True, type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    try:
        verify(args.checkout, args.sha, args.tree)
    except Exception:
        raise SystemExit("Owned requester scanner preflight failed") from None
    # Never restore output streams: a timed-out worker thread could be alive.
    result_fd = os.dup(1)
    try:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        try:
            run_scanner(args.run_id, commissioned_source().commit, commissioned_source().tree)
        except Exception:
            os.write(result_fd, b"Owned requester scanner did not produce a durable receipt\n")
            raise SystemExit(1) from None
        os.write(result_fd, b"Owned requester scanner produced one checkout-bound receipt\n")
    finally:
        os.close(result_fd)


if __name__ == "__main__":
    main()
