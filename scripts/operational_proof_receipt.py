"""Verify locally produced proof bytes and retain only hashes and check outcomes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_bytes(path, expected):
    if path.is_symlink() or not path.is_file() or digest(path) != expected:
        raise ValueError("Operational proof artifact is missing or has changed")
    return expected


def phase8(root, revision):
    manifest = root / "phase8-operational-manifest.json"
    data = json.loads(manifest.read_bytes())
    declared = data.pop("manifest_sha256")
    if (declared != hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
            or data["immutable_revision"] != revision or data["client_delivery_allowed"] is not False):
        raise ValueError("Operational report manifest identity or delivery scope changed")
    extensions = {"json": "json", "markdown": "md", "html": "html", "pdf": "pdf", "csv": "csv"}
    inventory = data["artifact_inventory"]
    if set(inventory) != {"en", "es"}:
        raise ValueError("Operational report is missing an edition")
    for language, surfaces in inventory.items():
        if set(surfaces) != set(extensions):
            raise ValueError("Incomplete operational report")
        for surface, ext in extensions.items():
            path = root / f"report-{language}.{ext}"
            item = surfaces[surface]
            if Path(item["path"]) != path.resolve() or path.stat().st_size != item["size_bytes"]:
                raise ValueError("Report component has a different path or length")
            checked_bytes(path, item["sha256"])
    return digest(manifest)


def bandit(root, revision):
    record = json.loads((root / "bandit-execution-record.json").read_bytes())
    results = root / "bandit-results.json"
    if (record["scanner"] != "bandit" or record["commit_sha"] != revision
            or record["exact_commit_match"] is not True or record["verified_complete"] is not True
            or record["status"] != "completed" or record["raw_exit_code"] not in (0, 1)):
        raise ValueError("Bandit did not complete on the selected revision")
    value = checked_bytes(results, record["artifact_sha256"])
    checked_bytes(root / "bandit-stderr.log", record["stderr_sha256"])
    payload = json.loads(results.read_bytes())
    if payload.get("errors") != []:
        raise ValueError("Bandit output lists skipped files or lacks its error inventory")
    findings = payload["results"]
    if not isinstance(findings, list) or len(findings) != record["finding_count"]:
        raise ValueError("Bandit finding count does not match retained output")
    return {"result_sha256": value, "findings": len(findings)}


def eslint_configuration(checkout, revision):
    if __package__:
        from .run_phase9_node_scanners import ESLINT_CONFIGS
    else:
        from run_phase9_node_scanners import ESLINT_CONFIGS

    top = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=checkout, text=True).strip()
    if Path(top).resolve() != checkout:
        raise ValueError("Node evidence directory must belong to the selected checkout")
    web = checkout / "apps" / "web"
    tracked = subprocess.check_output(
        ["git", "ls-tree", "-z", "--name-only", f"{revision}:apps/web"], cwd=checkout, text=True,
    ).split("\0")
    expected = [name for name in ESLINT_CONFIGS if name in tracked]
    present = [name for name in ESLINT_CONFIGS if (web / name).is_file()]
    if expected != present or subprocess.run(
        ["git", "diff", "--quiet", revision, "--", *("apps/web/" + name for name in ESLINT_CONFIGS)],
        cwd=checkout,
    ).returncode:
        raise ValueError("ESLint configuration differs from the selected checkout")
    return expected


def node(root, revision):
    manifest = json.loads((root / "manifest.json").read_bytes())
    if manifest["immutable_revision"] != revision:
        raise ValueError("Node scanner revision differs from checkout")
    configs = eslint_configuration(root.resolve().parent, revision)
    eslint = manifest["eslint"]
    if (eslint.get("configured") is not bool(configs)
            or eslint.get("configuration_files") != configs
            or (eslint["status"] == "not_applicable") != (not configs)):
        raise ValueError("ESLint applicability differs from the selected web checkout")
    result = {}
    for name, codes in (("typescript", (0,)), ("eslint", (0, 1))):
        scanner = manifest[name]
        if scanner["scanner"] != name or scanner["commit_sha"] != revision:
            raise ValueError("Node scanner identity mismatch")
        if name == "eslint" and scanner["status"] == "not_applicable":
            result[name] = {"status": "not_applicable"}
            continue
        if scanner["status"] != "completed" or scanner["raw_exit_code"] not in codes:
            raise ValueError("Node scanner did not complete")
        result[name] = {"status": "completed", "exit": scanner["raw_exit_code"],
                        "output_sha256": checked_bytes(root / f"{name}.log", scanner["artifact_sha256"])}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("phase8-pass", "phase8", "bandit", "node"))
    parser.add_argument("revision")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sha, tree = subprocess.check_output(["git", "show", "-s", "--format=%H %T"], text=True).split()
    run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    if args.revision != sha or not all(re.fullmatch(r"[1-9][0-9]{0,19}", v) for v in (run, attempt)):
        raise SystemExit("Proof must run on its specified checkout and attempt")
    identity = {"sha": sha, "tree": tree, "run_id": run, "run_attempt": attempt}
    if args.check == "phase8-pass":
        result = {"manifest_sha256": phase8(Path("phase8-evidence"), sha)}
    elif args.check == "phase8":
        hashes = []
        for index in ("one", "two"):
            data = json.loads(Path(f"phase8-{index}-verified.json").read_bytes())
            expected = digest(Path(f"phase8-pass-{index}.json"))
            if data != {**identity, "check": "phase8-pass", "result": {"manifest_sha256": expected}}:
                raise ValueError("Phase 8 verified bytes differ from this attempt's manifest")
            hashes.append(expected)
        result = {"verified_passes": 2, "manifest_sha256": hashes, "client_delivery_allowed": False}
    elif args.check == "bandit":
        result = bandit(Path("scanner-evidence/bandit"), sha)
    else:
        result = node(Path("phase9-node-scanner-evidence"), sha)
    args.output.write_text(json.dumps({**identity, "check": args.check, "result": result}, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
