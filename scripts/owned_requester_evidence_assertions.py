"""Check durable recovery and bilingual sealing without granting access."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

from scripts.owned_requester_evidence_readback import readback
from scripts.owned_requester_proof_preflight import commissioned_source, verify


def assert_same_assessment_and_seals(
    run_id: str, request_hash: str, sha: str, tree: str, *, compiler_commission=None, source_material=None,
) -> None:
    # Both reads open new PostgreSQL connections and verify the original scan.
    # This is durable readback, not a claim that an iPhone or OAuth was tested.
    from nico.comprehensive_review_decision_v1 import review_artifact_identity
    from nico.self_serve_candidate.report_issuance import _sealed_pair

    before = readback(run_id, request_hash, sha, tree, compiler_commission=compiler_commission)
    if compiler_commission is not None or source_material is not None:
        from scripts.owned_assessment_compiler_source import bind_assessment_compiler_source
        if compiler_commission is None or not isinstance(source_material, tuple) or len(source_material) != 2:
            raise ValueError("owned_compiler_source_projection_missing")
        manifest = (before["stage_results"]["repository_and_delivery_evidence"]
                    ["repository_evidence"]["execution_input_manifest"])
        bind_assessment_compiler_source(
            retained_manifest=manifest, source_inventory=source_material[0], source_mount=source_material[1],
            expected_source_mount_sha256=dict(compiler_commission.mount_digests)["source"],
        )
    expected = review_artifact_identity(before)
    if not before["terminal"] or not expected:
        raise ValueError("owned_proof_report_not_ready")
    editions = _sealed_pair(
        before,
        {
            "expected_artifact_identity": expected,
            # Exact-edition test assent applies to this isolated proof only.
            "automated_authorization_confirmed": True,
            "exact_artifact_confirmed": True,
            "automated_disclosure_confirmed": True,
        },
        pilot=False,
    )
    # No write, grant, activation, download, or external transport.
    if len(editions) != 2 or {edition.locale for edition in editions} != {"en", "es-MX"}:
        raise ValueError("owned_proof_bilingual_editions_missing")
    for edition in editions:
        content = edition.content
        if (not content.startswith(b"%PDF-") or len(content) != edition.binding.size
                or sha256(content).hexdigest() != edition.binding.sha256_hex):
            raise ValueError("owned_proof_edition_integrity_mismatch")
    after = readback(run_id, request_hash, sha, tree, compiler_commission=compiler_commission)
    if before != after or review_artifact_identity(after) != expected:
        raise ValueError("owned_proof_assessment_changed")


def main() -> None:
    import os
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--reservation-hash", required=True)
    args = parser.parse_args()
    try:
        verify(args.checkout, args.sha, args.tree)
    except Exception:
        raise SystemExit("Owned requester assertion preflight failed") from None
    result_fd = os.dup(1)
    try:
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        try:
            assert_same_assessment_and_seals(args.run_id, args.reservation_hash, commissioned_source().commit, commissioned_source().tree)
        except Exception:
            os.write(result_fd, b"Owned requester recovery or bilingual sealing did not qualify\n")
            raise SystemExit(1) from None
        os.write(result_fd, b"One assessment and both private edition seals verified\n")
    finally:
        os.close(result_fd)


if __name__ == "__main__":
    main()
