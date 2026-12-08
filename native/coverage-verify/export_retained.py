"""Project an authorized retained NICO assessment into the native coverage reader."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sys

from nico.comprehensive_coverage_reconciliation_v1 import snapshot_path_accounting
from nico.full_assessment_complexity_evidence import SOURCE_SUFFIXES, _is_source_path
from nico.snapshot_execution_inputs import verified_inventory_paths

MAX_RECORD_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_PATHS = 100_000
REPOSITORY = "BoneManTGRM/NICO"


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _project(record: dict) -> tuple[bytes, dict]:
    """Never derive source membership from printed counts or emit paths."""
    identity, stages = record["identity"], record["stage_results"]
    run_id, commit = identity["run_id"], identity["commit_sha"]
    if identity.get("repository") != REPOSITORY or not re.fullmatch(r"comprun_[0-9a-f]{32}", run_id):
        raise ValueError("assessment_identity")
    table = snapshot_path_accounting(stages, identity)
    if not table or len(table["rows"]) != 7:
        raise ValueError("snapshot_accounting_unverified")

    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    stage = stages["repository_and_delivery_evidence"]
    manifest = stage["repository_evidence"]["execution_input_manifest"]
    complexity = stage["complexity_evidence"]
    profile = complexity["profile_coverage"]
    tree = snapshot["tree_sha"]
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (commit, tree)):
        raise ValueError("snapshot_binding")
    inventory = verified_inventory_paths(manifest, commit, tree)
    if inventory is None:
        raise ValueError("inventory_unverified")
    submodules = {row["path"] for row in profile["submodule_entries"]}
    paths = {path for path in inventory if path.lower().endswith(SOURCE_SUFFIXES)} - submodules
    if not 0 < len(paths) <= MAX_PATHS:
        raise ValueError("inventory_path_budget")

    # The key is ephemeral and never leaves this process. IDs cannot be reused
    # to correlate paths between exports; both sections share this one mapping.
    key = secrets.token_bytes(32)
    opaque = sorted((hmac.digest(key, path.encode("utf-8"), "sha256").hex(), path) for path in paths)
    if len({path_id for path_id, _ in opaque}) != len(paths):
        raise ValueError("opaque_id_collision")
    sampled = set(profile["sampled_paths"])
    analyzed = set(complexity["analyzed_source_paths"])
    header = f"NICO-COVERAGE-1\t1282576027\t{run_id}\t{commit}\t{tree}\n"
    descriptors, observations = [], []
    for path_id, path in opaque:
        eligible = _is_source_path(path)
        descriptors.append(f"{path_id}\t{'E' if eligible else 'X'}\n")
        if not eligible:
            state = "X"
        elif path in analyzed:
            state = "A"
        elif path in sampled:
            state = "N"
        else:
            state = "U"
        observations.append(f"{path_id}\t{state}\n")
    stream = (header + "".join(descriptors) + "\n" + header + "".join(observations)).encode("ascii")
    if len(stream) > MAX_OUTPUT_BYTES:
        raise ValueError("export_byte_budget")
    # This independent reference comes from the reviewed Python accounting
    # path, not from running the native executable or summarizing its stream.
    rows = table["rows"]
    analyzed_count, without_result, unsampled, excluded = (row[1] for row in rows[:4])
    eligible = analyzed_count + without_result + unsampled
    counts = {
        "schema": "nico.coverage-counts.v1",
        "analyzed": analyzed_count,
        "sampled_without_result": without_result,
        "unsampled": unsampled,
        "excluded": excluded,
        "eligible": eligible,
        "supported": eligible + excluded,
        "eligible_fraction_applicable": eligible != 0,
    }
    if counts["supported"] != len(paths):
        raise ValueError("approved_coverage_population_mismatch")
    expected = (json.dumps(counts, separators=(",", ":")) + "\n").encode("ascii")
    receipt = {
        "schema": "nico.coverage-baseline-input.v1",
        "repository": REPOSITORY, "run_id": run_id, "commit_sha": commit, "tree_sha": tree,
        "input_sha256": hashlib.sha256(stream).hexdigest(),
        "expected_counts_sha256": hashlib.sha256(expected).hexdigest(),
        "qualification_passed": False,
    }
    return stream, receipt


def project(record: dict) -> bytes:
    return _project(record)[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-receipt", action="store_true",
                        help="write a private candidate receipt to an already-open file descriptor 3")
    args = parser.parse_args()
    try:
        source = sys.stdin.buffer.read(MAX_RECORD_BYTES + 1)
        if len(source) > MAX_RECORD_BYTES:
            raise ValueError("record_byte_budget")
        value = json.loads(source, object_pairs_hook=_object)
        output, receipt = _project(value)
    except (KeyError, TypeError, ValueError, AttributeError, OSError, RecursionError):
        print("nico_coverage_export_unverified", file=sys.stderr)
        return 1
    try:
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        if args.baseline_receipt:
            # Keep this pending receipt off stdout and logs. The operator owns
            # the private destinations and must check this command's exit.
            with os.fdopen(os.dup(3), "wb") as target:
                target.write((json.dumps(receipt, sort_keys=True) + "\n").encode("ascii"))
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
