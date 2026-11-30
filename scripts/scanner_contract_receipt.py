"""Keep real scanner output in the job and retain only its bound execution receipt."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree

from scripts.verify_owned_ci_skips import verify_report


CORE_MODULES = {
    "tests.test_scanner_live_contracts",
    "tests.test_scanner_completion_gate",
    "tests.test_hosted_provider_comprehensive_runtime_v1",
    "tests.test_approved_gitlab_scanner_fixture",
}
REAL_BINARIES = "test_real_binaries_use_final_bootstrap_on_synthetic_dependency"
LIVE_GITLAB = "test_real_gitlab_checkout_and_scanners_use_complete_immutable_ancestry"


def receipt(report, mode, *, sha, tree, run, attempt):
    if mode not in {"core", "gitlab"} or not all(re.fullmatch("[0-9a-f]{40}", value) for value in (sha, tree)):
        raise ValueError("Invalid scanner receipt identity")
    if not all(re.fullmatch("[1-9][0-9]{0,19}", value) for value in (run, attempt)):
        raise ValueError("Invalid scanner receipt attempt")
    verify_report(report)  # No skipped, failed, or errored tests in the selected population.
    cases = [(case.get("classname"), case.get("name")) for case in ElementTree.parse(report).iter("testcase")]
    scanner = "tests.test_scanner_live_contracts"
    if mode == "gitlab":
        if cases != [(scanner, LIVE_GITLAB)]:
            raise ValueError("Missing approved GitLab integration")
    elif ({module for module, _ in cases} != CORE_MODULES or cases.count((scanner, REAL_BINARIES)) != 1
          or (scanner, LIVE_GITLAB) in cases):
        raise ValueError("Incomplete scanner contract population")
    return {"schema": "nico.scanner-contract-receipt.v1", "suite": mode, "sha": sha, "tree": tree,
            "run_id": run, "run_attempt": attempt, "passed": len(cases),
            "junit_sha256": hashlib.sha256(report.read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("core", "gitlab"))
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sha, tree = subprocess.check_output(["git", "show", "-s", "--format=%H %T", "HEAD"], text=True).split()
    if sha != os.environ["GITHUB_SHA"]:
        raise SystemExit("Scanner checkout differs from the event commit")
    record = receipt(args.report, args.mode, sha=sha, tree=tree, run=os.environ["GITHUB_RUN_ID"],
                     attempt=os.environ["GITHUB_RUN_ATTEMPT"])
    args.output.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
