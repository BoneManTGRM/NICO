"""Read one ordinary requester proof's real, durable scanner evidence in CI."""
from __future__ import annotations

import argparse
import re
from collections.abc import Mapping
from pathlib import Path

from scripts.owned_requester_proof_preflight import FIXTURE, commissioned_source, verify


def _fresh_owned_typescript(raw, commission, *, run_id, scan_id, sha, tree) -> bool:
    from nico.nico_commissioned_typescript_inputs_v1 import Commission

    # Only the protected in-process driver supplies this commission. The
    # general issuer still handles its supported retained evidence sources.
    return (
        type(commission) is Commission
        and (commission.assessment_id, commission.scan_id) == (run_id, scan_id)
        and isinstance(commission.producer_commit, str)
        and re.fullmatch(r"[0-9a-f]{40}", commission.producer_commit) is not None
        and isinstance(raw, Mapping)
        and raw.get("execution_source") == "owned_confined_native_typescript"
        and raw.get("execution_observed_for_this_report") is True
        and raw.get("current_run") is True
        and raw.get("native_typecheck_input_trace_verified") is True
        and raw.get("native_typecheck_producer_commit") == commission.producer_commit
        and raw.get("native_typecheck_target_commit") == sha
        and raw.get("native_typecheck_target_tree") == tree
    )


def readback(run_id: str, reservation_hash: str, sha: str, tree: str, *, compiler_commission=None) -> dict:
    commissioned = commissioned_source()
    if (sha, tree) != (commissioned.commit, commissioned.tree):
        raise ValueError("owned_ordinary_source_pin_mismatch")
    import psycopg

    from nico.comprehensive_review_decision_v1 import report_package_from_record
    from nico.comprehensive_run_store import ComprehensiveRunStore
    from nico.self_serve_candidate import analyzer_evidence
    from nico.self_serve_candidate.scanner_dispatch import scan_id
    from nico.snapshot_scanner_worker import REQUESTER_PARENT_ANALYZERS
    from nico.storage import STORE, PostgresAdapter

    if not re.fullmatch(r"comprun_[0-9a-f]{32}", run_id):
        raise ValueError("invalid_proof_assessment")
    if (not isinstance(STORE.adapter, PostgresAdapter) or not STORE.persistence_available
            or STORE.adapter.database_url != FIXTURE):
        raise ValueError("durable_proof_store_unavailable")
    expected_scan = scan_id(reservation_hash)
    project = f"github-repository-{commissioned.repository_id}"
    # Run-store reads require tuple rows; the scanner adapter uses dict rows.
    store = ComprehensiveRunStore(
        lambda: psycopg.connect(FIXTURE, options="-c default_transaction_read_only=on"),
        dialect="postgres",
    )
    reservation = store.load_public_intake(run_id)
    payload = (reservation or {}).get("payload", {})
    binding = payload.get("requester_binding", {})
    # This is the commissioned disposable CI principal, not production OAuth.
    if (not reservation or reservation.get("status") != "accepted"
            or reservation.get("run_id") != run_id
            or reservation.get("accepted_commit_sha") != sha
            or reservation.get("request_sha256") != reservation_hash
            or payload.get("repository") != commissioned.repository
            or payload.get("customer_id") != "github-user-1"
            or payload.get("project_id") != project
            or binding.get("source_commit") != sha
            or type(binding.get("repository_id")) is not int
            or binding["repository_id"] != int(commissioned.repository_id)
            or any(type(binding.get(k)) is not int or binding[k] != 1
                   for k in ("actor_id", "app_id", "installation_id"))):
        raise ValueError("owned_proof_accepted_requester_reservation_mismatch")
    record = store.load_without_maintenance(run_id)
    identity = record["identity"]
    source = record["stage_results"]["immutable_repository_snapshot"]["snapshot"]["requester_source"]
    if (identity["run_id"] != run_id or identity["repository"] != commissioned.repository
            or identity["customer_id"] != payload["customer_id"]
            or identity["project_id"] != project or identity["commit_sha"] != sha
            or source["repository_id"] != int(commissioned.repository_id) or source["tree_sha"] != tree):
        raise ValueError("owned_proof_assessment_binding_mismatch")

    def one_scan():
        with STORE.adapter._connect() as db:
            rows = db.execute(
                """SELECT scan_id, status, payload FROM scanner_runs
                   WHERE customer_id=%s AND project_id=%s AND payload->>'run_id'=%s
                   LIMIT 2""",
                (identity["customer_id"], project, run_id),
            ).fetchall()
        if len(rows) != 1 or rows[0]["scan_id"] != expected_scan or rows[0]["status"] != "complete":
            raise ValueError("owned_proof_durable_scan_not_unique_and_complete")
        return rows[0]["payload"]

    before = one_scan()
    canonical = report_package_from_record(record)["json"]
    bound = analyzer_evidence._bound_rows(record, canonical)
    if (bound is None or bound[0] != before or set(bound[2]) != set(REQUESTER_PARENT_ANALYZERS)
            or not analyzer_evidence.analyzers_allow_issuance(record, canonical)):
        raise ValueError("owned_proof_issuer_did_not_accept_retained_observations")
    if compiler_commission is not None and not _fresh_owned_typescript(
        bound[2]["typescript"], compiler_commission, run_id=run_id, scan_id=expected_scan, sha=sha, tree=tree,
    ):
        raise ValueError("owned_proof_fresh_typescript_evidence_unverified")
    if (one_scan() != before or store.load_without_maintenance(run_id) != record
            or store.load_public_intake(run_id) != reservation):
        raise ValueError("owned_proof_changed_during_readback")
    return record


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--reservation-hash", required=True)
    args = parser.parse_args()
    try:
        # Before imports hydrate any storage adapter.
        verify(args.checkout, args.sha, args.tree)
        readback(args.run_id, args.reservation_hash, commissioned_source().commit, commissioned_source().tree)
    except Exception:
        # The runner never prints SQL details, report data, or tool output.
        raise SystemExit("Owned requester evidence readback failed") from None
    print("One durable owned requester scan satisfied the analyzer issuance gate")


if __name__ == "__main__":
    main()
