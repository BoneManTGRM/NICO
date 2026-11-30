#!/usr/bin/env python3
from __future__ import annotations

import mobile_restart_live_acceptance_v1 as recovery
import mobile_restart_live_acceptance_v3 as single_dispatch
import mobile_restart_live_acceptance_v4 as webkit_single_dispatch
from mobile_exact_sha_navigation_v1 import install_exact_sha_navigation
from mobile_pdf_download_action_proof_v1 import install_ui_pdf_download_proof
from provider_neutral_repository_locator_contract_v1 import (
    install_provider_neutral_repository_locator,
)

VERSION = "nico.mobile_restart_live_acceptance.webkit_pdf_download.v6"


def main(argv: list[str] | None = None) -> int:
    args = recovery.parse_args(argv)
    recovery._require_existing_source_args(args)
    handoff = recovery.load_source_receipt(
        args.source_proof,
        expected_sha=args.expected_sha,
        repository=args.repository,
        source_workflow_run_id=args.source_workflow_run_id,
        source_workflow_run_attempt=args.source_workflow_run_attempt,
        expected_proof_tool_sha=args.expected_proof_tool_sha,
    )
    install_exact_sha_navigation(single_dispatch, handoff["assessed_commit_sha"])
    install_provider_neutral_repository_locator(single_dispatch)
    install_ui_pdf_download_proof(recovery, source_proof_path=args.source_proof)
    return webkit_single_dispatch.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
