"""Collect private, exact-input Semgrep CE evidence for the remediation workflow."""
import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from scripts import staged_semgrep_predicates as predicates
from scripts.staged_semgrep_rules import check_population, freeze_config, require_engine, verify_rules
from scripts.verify_staged_semgrep import _Bundle, _findings, bundle_commitment


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def file_sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(canonical(data), encoding="utf-8")


def identity(repo):
    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=True, text=True).stdout.strip()

    commit, tree = git("show", "-s", "--format=%H %T", "HEAD").split()
    require(all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (commit, tree)), "git-object")
    require(Path(git("rev-parse", "--show-toplevel")).resolve() == repo, "repository-root")
    git("diff", "--no-ext-diff", "--quiet", "HEAD", "--")
    repo_name = os.environ.get("GITHUB_REPOSITORY")
    run_id, attempt = (os.environ.get(key, "") for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    require(repo_name == "BoneManTGRM/NICO" and os.environ.get("GITHUB_SHA") == commit
            and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (run_id, attempt)), "workflow-identity")
    return dict(repository=repo_name, commit=commit, tree=tree, github_sha=commit,
                run_id=run_id, run_attempt=attempt)


def inventory(repo, paths):
    result = {}
    for name in sorted(paths):
        path = repo / name
        require(path.resolve() == path and path.is_file(), "target-not-regular")
        result[name] = (path.stat().st_size, file_sha(path))
    return result


class Scanner:
    def __init__(self, repo, cli, private, evidence):
        self.repo = repo
        self.cli = cli
        self.private = private
        self.evidence = evidence
        self.bundle = _Bundle(evidence)
        self.core = None
        self.core_hash = None
        self.env = dict(os.environ)
        # A signed-in token selects another product and heap overrides change measured coverage.
        for key in ("SEMGREP_APP_TOKEN", "OCAMLRUNPARAM", "CAMLRUNPARAM", "SEMGREP_SETTINGS_FILE",
                    "SEMGREP_SEND_METRICS", "SEMGREP_USER_DATA_FOLDER"):
            self.env.pop(key, None)
        self.env.update(XDG_CONFIG_HOME=str(private), PYTHONDONTWRITEBYTECODE="1",
                        PYTHONHASHSEED="0", SEMGREP_ENABLE_VERSION_CHECK="0", SEMGREP_SEND_METRICS="off")
        version = subprocess.run([cli, "scan", "--version", "--disable-version-check"], cwd=repo,
                                 env=self.env, capture_output=True, check=True)
        require(version.stdout.strip() == predicates.SUPPORTED_VERSION.encode(), "unexpected-semgrep-version")

    def invoke(self, config, targets, stdout, plan=False):
        require(targets, "empty-explicit-selection")
        command = [self.cli, "scan", "--config", config, "--no-rewrite-rule-ids",
                   "--disable-version-check", "--jobs", "1", "--json", "--strict"]
        require(Path(config).is_absolute() and Path(config).is_file(), "expected-frozen-config")
        command.extend(["--metrics", "off"])
        if plan:
            command.append("--dump-command-for-core")
        try:
            with stdout.open("wb") as out:
                subprocess.run([*command, "--", *targets], cwd=self.repo, env=self.env,
                               stdout=out, stderr=subprocess.DEVNULL, check=True)
        except subprocess.CalledProcessError as exc:
            if plan:
                raise ValueError("semgrep-plan-failed") from None
            # Strict exits never produce a seal. Keep scanner text and paths private.
            reason = {3: "target-parse", 4: "rule-parse", 5: "invalid-yaml",
                      7: "missing-config", 8: "invalid-language"}.get(exc.returncode, "failed")
            raise ValueError("semgrep-scan-" + reason) from None

    def plan(self, directory, config, paths, prefix=""):
        dest = self.evidence / directory
        dest.mkdir(parents=True, exist_ok=True)
        state = self.private / ".semgrep"
        command = self.private / "core-command"
        # Eliminate stale native plans, including when the CLI exits before invoking core.
        if state.exists():
            for path in [state / "semgrep_targets.txt", *state.glob("semgrep_rules_*.json")]:
                path.unlink(missing_ok=True)
        self.invoke(config, paths, command, plan=True)
        binary, separator, _ = command.read_text(encoding="utf-8").strip().partition(" -json -rules ")
        require(separator and "\n" not in binary and Path(binary).is_absolute(), "unknown-core-command")
        binary = Path(binary).resolve(strict=True)
        require(binary.name == "semgrep-core" and binary.is_file() and not binary.is_relative_to(self.repo),
                "unknown-core-binary")
        if self.core is None:
            self.core, self.core_hash = binary, file_sha(binary)
        require(self.core == binary, "scanner-engine-changed")
        require_engine(binary, self.core_hash)
        shards = sorted(state.glob("semgrep_rules_*.json"))
        require(len(shards) == 1 and shards[0].name == "semgrep_rules_0.json", "unsupported-rule-sharding")
        shutil.copyfile(shards[0], dest / (prefix + "rules.json"))
        shutil.copyfile(state / "semgrep_targets.txt", dest / (prefix + "targets.json"))
        rules, targets = self.bundle.plan(directory, prefix)
        if directory == "full" and "NICO_SEMGREP_CORE" in os.environ:
            check_population(rules=rules.items(), targets=targets.keys())
        return rules, targets

    def stage(self, name, config, args, expected_rules, inventory_by_path, expected_targets=None):
        directory = "stages/" + name
        before = self.plan(directory, config, args)
        require(before[0] == expected_rules, "stage-rule-drift")
        if expected_targets is not None:
            require(before[1] == expected_targets, "stage-target-drift")
        paths = {path for path, _ in before[1].values()}
        require(paths <= inventory_by_path.keys(), "unbound-stage-target")
        self.invoke(config, args, self.evidence / directory / "scan.json")
        data = self.bundle.read(directory + "/scan.json")
        timing = data.get("time") if isinstance(data, dict) else None
        timeouts = timing.get("fixpoint_timeouts") if isinstance(timing, dict) else None
        if isinstance(timeouts, list) and timeouts:
            raise ValueError(f"stage-{name[:13]}-unfinished-{len(timeouts)}")
        _findings(data, set(expected_rules), paths, inventory_by_path)
        require(before == self.plan(directory, config, args, "confirm-"), "stage-plan-changed")
        write_json(self.evidence / directory / "exit.json", {"plan": 0, "scan": 0, "confirm": 0})
        return before[1]


def collect(repo: Path, semgrep: Path, config: str, output_dir: Path) -> str:
    repo, cli = Path(repo).resolve(strict=True), Path(semgrep).resolve(strict=True)
    require(cli.is_file() and os.access(cli, os.X_OK) and not cli.is_relative_to(repo), "untrusted-cli-path")
    config = "auto" if str(config) == "auto" else str(Path(config).resolve(strict=True))
    output = Path(output_dir).absolute()
    require(output == output.resolve() and not output.is_relative_to(repo) and not output.exists(),
            "private-output-directory")
    require(output.parent.is_dir(), "private-output-parent")
    bound_identity = identity(repo)
    scanner_hash = file_sha(cli)
    with tempfile.TemporaryDirectory(prefix=".nico-semgrep-", dir=output.parent) as temporary:
        private = Path(temporary)
        evidence = private / "evidence"
        evidence.mkdir(mode=0o700)
        scanner = Scanner(repo, cli, private, evidence)
        requested = evidence / "requested.yaml"
        raw_rules = freeze_config(config, requested)
        rules, full_targets = scanner.plan("full", requested, ["."])
        verify_rules(raw_rules, rules)
        require(rules and full_targets, "empty-full-plan")
        paths = {path for path, _ in full_targets.values()}
        inputs = inventory(repo, paths)
        write_json(evidence / "inventory.json", [[name, *item] for name, item in inputs.items()])
        staged = {ident for ident, rule in rules.items() if ident in predicates.RULE_HASHES
                  and sha(canonical(rule).encode()) == predicates.RULE_HASHES[ident]}
        decisions = {}
        stages = []
        union = set()
        rest = {ident: rule for ident, rule in rules.items() if ident not in staged}
        if rest:
            config_file = private / "rest.json"
            write_json(config_file, {"rules": list(rest.values())})
            rest_targets = scanner.stage("rest", config_file, ["."], rest, inputs)
            union.update(rest_targets)
            stages.append(dict(name="rest", rule_ids=sorted(rest), scope="full", executed=True))

        for ident in sorted(staged):
            rule = rules[ident]
            name = "rule-" + sha(ident.encode())
            scope_name = "scopes/" + name
            config_file = private / (name + ".json")
            write_json(config_file, {"rules": [rule]})
            scoped_rules, targets = scanner.plan(scope_name, config_file, ["."])
            require(scoped_rules == {ident: rule} and targets.keys() <= full_targets.keys(),
                    "original-rule-scope-drift")
            union.update(targets)
            analyzers = defaultdict(set)
            for path, analyzer in targets.values():
                analyzers[path].add(analyzer)
            if ident == predicates.PYTHON_RULE:
                predicates.prepare_python_parses(scanner.core, (repo / path for path in analyzers))
            excluded = {}
            for path, target_analyzers in sorted(analyzers.items()):
                raw = (repo / path).read_bytes()
                require((len(raw), sha(raw)) == inputs[path], "predicate-target-changed")
                reasons = {
                    predicates.exclusion_reason(rule, predicates.SUPPORTED_VERSION, raw, analyzer,
                                                core=scanner.core, target_path=repo / path)
                    for analyzer in target_analyzers
                }
                if len(reasons) == 1 and None not in reasons:
                    reason = reasons.pop()
                    require(isinstance(reason, str) and reason, "invalid-exclusion")
                    excluded[path] = reason
            decisions[ident] = excluded
            chosen = sorted(analyzers.keys() - excluded.keys())
            if chosen:
                selected = {key: value for key, value in targets.items() if value[0] not in excluded}
                args = chosen if excluded else ["."]
                scanner.stage(name, config_file, args, scoped_rules, inputs, selected)
            stages.append(dict(name=name, rule_ids=[ident], scope=scope_name, executed=bool(chosen)))

        require(union == full_targets.keys(), "stages-do-not-cover-original-plan")
        frozen = evidence / "full/rules.json"
        require(scanner.plan("final", frozen, ["."]) == (rules, full_targets), "full-plan-changed")
        require(inputs == inventory(repo, paths) and identity(repo) == bound_identity, "snapshot-changed")
        require(scanner_hash == file_sha(cli) and scanner.core_hash == file_sha(scanner.core), "engine-changed")
        write_json(evidence / "decisions.json", decisions)
        write_json(evidence / "manifest.json", dict(schema="nico.staged_semgrep.v1", **bound_identity,
                   version=predicates.SUPPORTED_VERSION, scanner_sha256=scanner_hash,
                   core_sha256=scanner.core_hash, stages=stages))
        commitment = bundle_commitment(evidence)
        # Reserve the public pathname exclusively and move only a completed capture into it.
        output.mkdir(mode=0o700)
        try:
            evidence.replace(output)
        except OSError:
            output.rmdir()
            raise
    return commitment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--semgrep", type=Path, required=True)
    parser.add_argument("--config", default="auto")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        value = collect(args.repo, args.semgrep, args.config, args.output_dir)
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        # Scanner, target and rule text can contain customer data. Never log their content.
        code = str(exc) if type(exc) is ValueError else ""
        message = code if re.fullmatch(r"[a-z][a-z0-9-]{0,80}", code) else "invalid-capture"
        print(f"Staged Semgrep collection failed ({message})", file=sys.stderr)
        return 1
    print(value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
