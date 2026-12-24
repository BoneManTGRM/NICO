"""Bind Security Audit's single, unfiltered CE scan to its actual inputs."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

from scripts.collect_staged_semgrep import (
    Scanner, canonical, file_sha, freeze_config, identity, inventory, require, sha, verify_rules,
)
from scripts.verify_staged_semgrep import _findings


def digest(value):
    return sha(canonical(value).encode())


def reconcile(data, rules, targets, inputs):
    paths = {path for path, _ in targets.values()}
    require(rules and paths and paths == inputs.keys(), "inventory-mismatch")
    findings = _findings(data, set(rules), paths, inputs)
    if "NICO_SEMGREP_CORE" in os.environ:
        from scripts.staged_semgrep_rules import check_population
        check_population(findings=findings)
    locations = {(row["check_id"], row["path"], row["start"]["offset"], row["end"]["offset"])
                 for row in findings}
    require(len(locations) == len(findings), "ambiguous-finding-multiplicity")


def collect(repo, cli, temp, config="auto"):
    run = identity(repo)
    require(not cli.is_relative_to(repo) and not temp.is_relative_to(repo), "isolation")
    destination = repo / "semgrep.json"
    require(not destination.exists() and not destination.is_symlink(), "stale-scan")
    cli_hash = file_sha(cli)
    with tempfile.TemporaryDirectory(dir=temp) as directory:
        private = Path(directory)
        evidence = private / "evidence"
        evidence.mkdir()
        scanner = Scanner(repo, cli, private, evidence)
        requested = evidence / "requested.yaml"
        raw = freeze_config(config, requested)
        config_hash = file_sha(requested)
        rules, targets = scanner.plan("full", requested, ["."])
        verify_rules(raw, rules)
        paths = {path for path, _ in targets.values()}
        inputs = inventory(repo, paths)
        # Use the whole native plan. No predicate pruning, retries or result merging.
        report = evidence / "scan.json"
        scanner.invoke(requested, ["."], report)
        data = scanner.bundle.read("scan.json")
        require(scanner.plan("final", requested, ["."]) == (rules, targets)
                and file_sha(requested) == config_hash and inventory(repo, paths) == inputs
                and identity(repo) == run and file_sha(cli) == cli_hash
                and file_sha(scanner.core) == scanner.core_hash, "changed-scan-input")
        # Retain the exact original report for the existing manifest, even on timeout.
        with destination.open("xb") as output:
            output.write(report.read_bytes())
        findings = data["results"]
        timeouts = data["time"]["fixpoint_timeouts"]
        # Only bounded counts and commitments go to the authenticated step log.
        record = dict(run, cli_sha256=cli_hash, core_sha256=scanner.core_hash,
                      config_sha256=config_hash, report_sha256=file_sha(destination))
        for key, population in (
            ("rules", rules.items()), ("targets", targets.keys()), ("inputs", inputs.items()),
            ("findings", findings), ("timeouts", timeouts),
        ):
            members = sorted(map(digest, population))
            record[key] = {"count": len(members), "sha256": digest(members)}
        try:
            reconcile(data, rules, targets, inputs)
        except ValueError:
            return dict(record, complete=False)
        return dict(record, complete=True)


if __name__ == "__main__":
    try:
        scope = collect(Path.cwd(), Path(shutil.which("semgrep")).resolve(strict=True),
                            Path(os.environ["RUNNER_TEMP"]).resolve(strict=True))
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            print("scope=" + canonical(scope), file=output)
    except Exception:
        sys.exit("Semgrep collection or scope binding failed")
    # Distinguish a retained partial scan from a collector failure.
    sys.exit(0 if scope["complete"] else 42)
