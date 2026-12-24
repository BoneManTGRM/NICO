"""Verify private, run-bound Semgrep evidence against the collection-time seal."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile

from scripts.staged_semgrep_predicates import (
    PYTHON_RULE, RULE_HASHES, SUPPORTED_VERSION, exclusion_reason, prepare_python_parses,
)


def _require(condition, code):
    if not condition:
        raise ValueError("staged Semgrep evidence rejected: " + code)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate-json-key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("staged Semgrep evidence rejected: nonfinite-json")


def _private_files(root):
    _require(root.is_dir() and not root.is_symlink(), "bundle-root")
    names = []
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        _require(stat.S_ISREG(mode) or stat.S_ISDIR(mode), "bundle-entry")
        if stat.S_ISREG(mode):
            names.append(path.relative_to(root).as_posix())
    _require(bool(names), "empty-bundle")
    return sorted(names)


def bundle_component(evidence: Path) -> dict:
    """Describe the actual canonical private filename-and-digest index."""
    root = Path(evidence)
    files = [[name, _sha((root / name).read_bytes())] for name in _private_files(root)]
    index = _canonical(files).encode()
    return {"bytes": len(index), "sha256": _sha(index)}


def bundle_commitment(evidence: Path) -> str:
    """The workflow seals this value immediately after collection."""
    return bundle_component(evidence)["sha256"]


def _safe_path(name):
    _require(isinstance(name, str) and bool(name) and "\x00" not in name, "target-path")
    path = PurePosixPath(name)
    _require(not path.is_absolute() and path.parts and ".." not in path.parts
             and path.as_posix() == name and not any(ord(c) < 32 or ord(c) == 127 for c in name), "target-path")
    return name


class _Bundle:
    def __init__(self, root):
        self.root = root
        self.consumed = set()

    def read(self, name):
        self.consumed.add(name)
        return json.loads((self.root / name).read_bytes(), object_pairs_hook=_object,
                          parse_constant=_invalid_constant)

    def plan(self, directory, prefix=""):
        payload = self.read(f"{directory}/{prefix}rules.json")
        _require(isinstance(payload, dict) and set(payload) == {"rules"}
                 and isinstance(payload["rules"], list), "rule-plan")
        rules = {}
        for rule in payload["rules"]:
            _require(isinstance(rule, dict), "rule-shape")
            ident = rule.get("id")
            _require(isinstance(ident, str) and ident.strip() and ident not in rules, "rule-id")
            rules[ident] = rule
        payload = self.read(f"{directory}/{prefix}targets.json")
        _require(isinstance(payload, list) and len(payload) == 2 and payload[0] == "Targets"
                 and isinstance(payload[1], list), "target-plan")
        targets = {}
        for entry in payload[1]:
            _require(isinstance(entry, list) and len(entry) == 2 and entry[0] == "CodeTarget"
                     and isinstance(entry[1], dict), "core-target")
            target = entry[1]
            _require(isinstance(target.get("analyzer"), str) and bool(target["analyzer"])
                     and set(target) == {"path", "analyzer", "products"}
                     and isinstance(target.get("path"), dict) and set(target["path"]) == {"fpath", "ppath"},
                     "core-target")
            path = _safe_path(target["path"].get("fpath"))
            _require(target["path"].get("ppath") == "/" + path, "project-path")
            products = target.get("products")
            _require(isinstance(products, list) and products and all(isinstance(x, str) for x in products),
                     "target-products")
            key = _canonical(entry)
            _require(key not in targets, "duplicate-core-target")
            targets[key] = (path, target["analyzer"])
        return rules, targets


def _identity(meta, repo):
    identity = subprocess.run(["git", "show", "-s", "--format=%H %T", "HEAD"], cwd=repo,
                              capture_output=True, check=True, text=True).stdout.strip().split()
    _require(len(identity) == 2 and all(re.fullmatch(r"[0-9a-f]{40}", v) for v in identity),
             "checkout-identity")
    commit, tree = identity
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=repo, check=True,
                         capture_output=True, text=True).stdout.strip()
    _require(repo == Path(top).resolve(), "checkout-root")
    unchanged = subprocess.run(["git", "diff", "--no-ext-diff", "--quiet", "HEAD", "--"], cwd=repo,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _require(unchanged.returncode == 0, "tracked-input-drift")
    _require(os.environ.get("GITHUB_REPOSITORY") == "BoneManTGRM/NICO"
             and meta.get("commit") == meta.get("github_sha") == os.environ.get("GITHUB_SHA") == commit
             and meta.get("tree") == tree, "run-identity")
    for field, variable in (("run_id", "GITHUB_RUN_ID"), ("run_attempt", "GITHUB_RUN_ATTEMPT")):
        actual = os.environ.get(variable, "")
        _require(re.fullmatch(r"[1-9][0-9]{0,19}", actual) and meta.get(field) == actual, "run-identity")


def _inventory(rows, path_set, repo):
    _require(isinstance(rows, list), "inventory")
    files = {}
    for row in rows:
        _require(isinstance(row, list) and len(row) == 3, "inventory-entry")
        path = _safe_path(row[0])
        length, digest = row[1:]
        _require(path not in files and type(length) is int and length >= 0
                 and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "inventory-entry")
        local = repo / path
        _require(local.resolve() == local and local.is_file(), "target-type")
        data = local.read_bytes()
        _require(len(data) == length and _sha(data) == digest, "target-bytes")
        files[path] = (length, digest)
    _require(list(files) == sorted(path_set), "inventory-scope")
    return files


def _position(position):
    _require(isinstance(position, dict) and all(type(position.get(k)) is int
             for k in ("line", "col", "offset")) and position["line"] >= 1 and position["col"] >= 1
             and position["offset"] >= 0, "finding-position")
    return position["line"], position["col"], position["offset"]


def _findings(data, rule_ids, paths, inventory):
    _require(isinstance(data, dict) and data.get("version") == SUPPORTED_VERSION
             and data.get("engine_requested") == "OSS", "scan-engine")
    _require(data.get("errors") == [] and data.get("skipped_rules") == [], "scan-diagnostics")
    timing = data.get("time")
    _require(isinstance(timing, dict) and timing.get("fixpoint_timeouts") == [], "scan-timeouts")
    reported = data.get("paths")
    _require(isinstance(reported, dict) and reported.get("skipped", []) in (None, [])
             and isinstance(reported.get("scanned"), list), "scan-paths")
    scanned = reported["scanned"]
    _require(len(scanned) == len(paths) and all(isinstance(x, str) for x in scanned)
             and set(scanned) == paths, "scan-scope")
    findings = data.get("results")
    _require(isinstance(findings, list), "scan-results")
    for row in findings:
        _require(isinstance(row, dict) and isinstance(row.get("check_id"), str)
                 and row["check_id"] in rule_ids and isinstance(row.get("path"), str)
                 and row["path"] in paths, "finding-scope")
        start, end = _position(row.get("start")), _position(row.get("end"))
        _require(start[:2] <= end[:2] and start[2] <= end[2] <= inventory[row["path"]][0],
                 "finding-range")
        extra = row.get("extra")
        _require(isinstance(extra, dict) and extra.get("engine_kind") == "OSS"
                 and isinstance(extra.get("severity"), str) and bool(extra["severity"].strip())
                 and isinstance(extra.get("message"), str) and isinstance(extra.get("metadata"), dict),
                 "finding-details")
    return findings


def _native_core(repo, advertised_digest):
    # The collector may use an explicit stock installation (including a local
    # replay). Accept an independent path only with the sealed binary digest.
    explicit = os.environ.get("NICO_SEMGREP_CORE")
    choices = [Path(explicit)] if explicit else []
    from_path = shutil.which("semgrep-core")
    if from_path:
        choices.append(Path(from_path))
    cli = shutil.which("semgrep")
    if cli:
        venv = Path(cli).resolve().parent.parent
        choices.extend(venv.glob("lib/python*/site-packages/semgrep/bin/semgrep-core"))
    for candidate in choices:
        path = candidate.resolve()
        if path.is_file() and not path.is_relative_to(repo) and os.access(path, os.X_OK):
            if _sha(path.read_bytes()) == advertised_digest:
                return path
    return None


def _confirm_restricted_residual(repo, rules, captured, inventory, full, cli_digest):
    if captured == full:
        return
    # The full collection-time plan is sealed outside the bundle. When the
    # residual config selects fewer entries, replan its frozen rules with the
    # stock CLI, then project onto original files. Later workflow artifacts can
    # appear in '.', but cannot masquerade as original byte-verified targets.
    cli = os.environ.get("NICO_SEMGREP_CLI") or shutil.which("semgrep")
    _require(cli, "restricted-residual-planner-unavailable")
    executable = Path(cli).resolve(strict=True)
    _require(not executable.is_relative_to(repo) and _sha(executable.read_bytes()) == cli_digest,
             "restricted-residual-planner-digest")
    with tempfile.TemporaryDirectory(prefix="nico-semgrep-plan-") as directory:
        scratch = Path(directory).resolve()
        _require(not scratch.is_relative_to(repo), "planner-state-inside-target")
        config = scratch / "rules.json"
        config.write_text(_canonical({"rules": list(rules.values())}), encoding="utf-8")
        env = dict(os.environ, XDG_CONFIG_HOME=str(scratch), PYTHONHASHSEED="0",
                   SEMGREP_SEND_METRICS="off", SEMGREP_ENABLE_VERSION_CHECK="0", PYTHONDONTWRITEBYTECODE="1")
        for key in ("SEMGREP_APP_TOKEN", "SEMGREP_SETTINGS_FILE", "SEMGREP_USER_DATA_FOLDER",
                    "OCAMLRUNPARAM", "CAMLRUNPARAM"):
            env.pop(key, None)
        args = [str(executable), "scan", "--config", str(config), "--no-rewrite-rule-ids", "--metrics", "off",
                "--disable-version-check", "--jobs", "1", "--json", "--dump-command-for-core", "."]
        result = subprocess.run(args, cwd=repo, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _require(result.returncode == 0, "restricted-residual-plan-failed")
        state = scratch / ".semgrep"
        output_rules = list(state.glob("semgrep_rules_*.json"))
        _require(len(output_rules) == 1, "restricted-residual-plan-format")
        # Read the native planner outputs with exactly the same type checks as
        # the sealed stage plans, without letting them enter the private bundle.
        output_rules[0].rename(state / "rules.json")
        (state / "semgrep_targets.txt").rename(state / "targets.json")
        planned_rules, planned = _Bundle(scratch).plan(".semgrep")
        _require(planned_rules == rules, "restricted-residual-rule-drift")
        _require(captured == {key: value for key, value in planned.items() if value[0] in inventory},
                 "residual-scope-narrowed")


def _verify(bundle, repo):
    meta = bundle.read("manifest.json")
    _require(isinstance(meta, dict) and meta.get("schema") == "nico.staged_semgrep.v1"
             and meta.get("version") == SUPPORTED_VERSION
             and meta.get("repository") == "BoneManTGRM/NICO", "manifest")
    _identity(meta, repo)
    for key in ("scanner_sha256", "core_sha256"):
        _require(isinstance(meta.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", meta[key]), "engine-digest")
    core = _native_core(repo, meta["core_sha256"])
    original, full_targets = bundle.plan("full")
    _require(original and (original, full_targets) == bundle.plan("final"), "full-replan")
    from scripts.staged_semgrep_rules import check_population, read_requested, require_engine, verify_rules
    require_engine(core, meta["core_sha256"])
    bundle.consumed.add("requested.yaml")
    verify_rules(read_requested(bundle.root / "requested.yaml"), original)
    all_paths = {path for path, _ in full_targets.values()}
    inventory = _inventory(bundle.read("inventory.json"), all_paths, repo)
    focused = {rid: rule for rid, rule in original.items()
               if rid in RULE_HASHES and _sha(_canonical(rule).encode()) == RULE_HASHES[rid]}
    if PYTHON_RULE in focused:
        prepare_python_parses(core, (repo / path for path, analyzer in full_targets.values() if analyzer == "python"))
    remaining = {rid: r for rid, r in original.items() if rid not in focused}
    expected = {"rule-" + _sha(rid.encode()): {rid: rule} for rid, rule in focused.items()}
    if remaining:
        expected["rest"] = remaining
    decisions = bundle.read("decisions.json")
    _require(isinstance(decisions, dict) and set(decisions) == set(focused), "decision-rules")
    stages = meta.get("stages")
    _require(isinstance(stages, list) and all(isinstance(s, dict) and isinstance(s.get("name"), str)
             for s in stages), "stages")
    _require(len(stages) == len(expected) and {s["name"] for s in stages} == set(expected), "stage-partition")
    findings = []
    accounted_targets = set()
    for stage in stages:
        name = stage["name"]
        rules = expected[name]
        ids = stage.get("rule_ids")
        _require(isinstance(ids, list) and all(isinstance(i, str) for i in ids)
                 and len(ids) == len(rules) and set(ids) == set(rules)
                 and type(stage.get("executed")) is bool, "stage-rules")
        directory = "stages/" + name
        if name == "rest":
            _require(stage.get("scope") == "full" and stage["executed"], "rest-scope")
            # The original CLI planned this residual config against '.' and confirmed
            # the same scope after executing it. Its native per-analyzer selection
            # may be smaller than the complete mixed-rule target plan.
            expected_targets = None
        else:
            rid, rule = next(iter(rules.items()))
            scope_name = "scopes/" + name
            _require(stage.get("scope") == scope_name, "rule-scope")
            scope_rules, scope_targets = bundle.plan(scope_name)
            _require(scope_rules == rules, "scope-rules")
            # These exact reviewed rules have no path filter. Their applicable
            # analyzers therefore select the original planner's whole language scope.
            languages = set(rule["languages"])
            _require(scope_targets == {k: v for k, v in full_targets.items() if v[1] in languages},
                     "incomplete-rule-scope")
            accounted_targets.update(scope_targets)
            by_file = {}
            for path, analyzer in scope_targets.values():
                by_file.setdefault(path, set()).add(analyzer)
            excluded = {}
            for path, analyzers in by_file.items():
                content = (repo / path).read_bytes()
                _require(_sha(content) == inventory[path][1], "decision-bytes")
                reasons = {exclusion_reason(rule, SUPPORTED_VERSION, content, a,
                                            core=core, target_path=repo / path) for a in analyzers}
                if len(reasons) == 1 and None not in reasons:
                    excluded[path] = reasons.pop()
            _require(decisions[rid] == excluded, "exclusion-proof")
            expected_targets = {k: v for k, v in scope_targets.items() if v[0] not in excluded}
            _require(stage["executed"] == bool(expected_targets), "stage-execution")
            if not stage["executed"]:
                _require(not (bundle.root / directory).exists(), "unexpected-stage-capture")
                continue

        planned_rules, stage_targets = bundle.plan(directory)
        _require(planned_rules == rules and (planned_rules, stage_targets) == bundle.plan(directory, "confirm-"),
                 "stage-replan")
        _require(set(stage_targets) <= set(full_targets), "stage-targets")
        if expected_targets is not None:
            _require(stage_targets == expected_targets, "stage-eligible-targets")
        else:
            _confirm_restricted_residual(repo, rules, stage_targets, inventory, full_targets, meta["scanner_sha256"])
            accounted_targets.update(stage_targets)
        exit_codes = bundle.read(directory + "/exit.json")
        _require(isinstance(exit_codes, dict) and set(exit_codes) == {"plan", "scan", "confirm"}
                 and all(type(v) is int and v == 0 for v in exit_codes.values()), "stage-exit")
        paths = {path for path, _ in stage_targets.values()}
        findings.extend(_findings(bundle.read(directory + "/scan.json"), rules, paths, inventory))
    _require(accounted_targets == set(full_targets), "unaccounted-targets")
    _require(set(_private_files(bundle.root)) == bundle.consumed, "unexpected-private-input")
    expected_dirs = {str(parent) for name in bundle.consumed for parent in PurePosixPath(name).parents
                     if str(parent) != "."}
    actual_dirs = {p.relative_to(bundle.root).as_posix() for p in bundle.root.rglob("*") if p.is_dir()}
    _require(actual_dirs == expected_dirs, "unexpected-directory")
    if "NICO_SEMGREP_CORE" in os.environ:
        check_population(rules=original.items(), targets=full_targets.keys(), findings=findings)
    return findings


def verify_staged_semgrep(evidence: Path, repo: Path) -> tuple[list[dict], str]:
    """Return unmodified finding rows and a digest only after independent verification."""
    try:
        root = Path(evidence)
        repository = Path(repo).resolve(strict=True)
        _require(not root.resolve(strict=True).is_relative_to(repository), "evidence-inside-target")
        seal = os.environ.get("NICO_SEMGREP_CAPTURE_SHA256", "")
        _require(re.fullmatch(r"[0-9a-f]{64}", seal) and seal == bundle_commitment(root), "capture-anchor")
        findings = _verify(_Bundle(root), repository)
        _require(bundle_commitment(root) == seal, "capture-changed")
        return findings, seal
    except ValueError as exc:
        if str(exc).startswith("staged Semgrep evidence rejected: "):
            raise
        raise ValueError("staged Semgrep evidence rejected: malformed-private-input") from None
    except (AttributeError, IndexError, KeyError, OSError, RecursionError, TypeError, subprocess.SubprocessError):
        raise ValueError("staged Semgrep evidence rejected: unavailable-private-input") from None


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("expected a private Semgrep bundle directory")
    try:
        print(bundle_commitment(Path(sys.argv[1])))
    except (OSError, ValueError):
        raise SystemExit("unable to seal private Semgrep evidence") from None
