"""Private offline review. No repository acquisition, policy installation or assessment."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from nico import ordinary_architecture_approval as approval
from nico import ordinary_architecture_boundary_v1 as boundary
from nico import ordinary_architecture_evaluator_v1 as candidate
from nico import ordinary_architecture_receipt as projection
from nico import source_architecture_evidence_v1 as observer
from scripts import ordinary_architecture_evidence_v1 as diagnostic
from scripts import ordinary_architecture_origins as origins
from scripts import ordinary_architecture_split as split_policy
from scripts import ordinary_offline_source_preflight as offline

_ROOT = Path(__file__).resolve().parents[1]
_FORMS = "docs/ordinary_architecture_candidate"
# Reject the isolated 5f0b28a8 continuation even in a clone without its
# history. Compare the unaffected product files only. Never a release pin.
_TRANSPLANT = {b"nico/" + name + b".py" for name in (
    b"ordinary_architecture_receipt", b"ordinary_architecture_evaluator_v1",
    b"ordinary_architecture_approval", b"source_architecture_evidence_v1", b"ordinary_score_inputs",
    b"ordinary_architecture_review_export", b"ordinary_architecture_boundary_v1", b"ordinary_delivery_scores",
    b"ordinary_workflow_receipt", b"ordinary_workflow_controls", b"comprehensive_native_providers_v3",
    b"snapshot_repository_evidence", b"self_serve_candidate/report_store")}
_EXCLUDED_PRODUCT = "660bba62afb1073e5fb9d11fc62491eeefb6ea820cf18652fcb20f7fad75154c"
_SPLITS = ("calibration", "holdout", "excluded")
_DOCS = ("rubric", "calibration", "holdout_result", "approval")
_FREEZE = "nico.architecture-review-inventory.v3"


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha(raw):
    return sha256(raw).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _write(path, value):
    with path.open("xb") as stream:
        stream.write(_encode(value))


def _private_dir(path):
    if path.resolve().is_relative_to(_ROOT):
        raise ValueError("private_output_must_be_outside_checkout")
    path.mkdir(mode=0o700, exist_ok=False)


def _git(*args):
    # Same local-only boundary as the inventory reader. Never follow a
    # caller's GIT_DIR, object replacement or configured checkout hooks.
    return subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", *args],
                          cwd=_ROOT, env=origins._ENV, check=True, capture_output=True).stdout


class SourceError(ValueError):
    """Only fixed local diagnostic codes may reach the private operator."""
    def __init__(self, reason):
        self.reason = "architecture_study_" + reason
        super().__init__(self.reason)


_STUDY_SOURCE = Path("/run/nico/ordinary-review/source")


def _study_source(commit, tree):
    """Bind the private read-only snapshot to the signed plan and installed program.

    Never import from the mount. The host verifies the signed deployment
    independently. Its SHA is a constraint, never an object source.
    """
    if not all(type(v) is str and re.fullmatch("[0-9a-f]{40}", v) and v.strip("0")
               for v in (commit, tree)):
        raise SourceError("full_pins_required")
    if not os.getenv("RAILWAY_GIT_COMMIT_SHA"):
        raise SourceError("deployment_commit_missing")
    if (os.getenv("RAILWAY_GIT_COMMIT_SHA") != commit
            or os.getenv("NICO_RELEASE_COMMIT_SHA", commit) != commit):
        raise SourceError("deployment_commit_mismatch")
    reviewer, snapshot = _STUDY_SOURCE / "reviewer", _STUDY_SOURCE / "snapshot.git"
    try:
        proof = offline.verify_source(reviewer, snapshot, commit, tree, installed=_ROOT, readonly=True)
        if proof["status"] != "source_match":
            raise SourceError("reviewed_bytes_mismatch")
        return reviewer / ".git"
    except SourceError:
        raise
    except offline.SourceMismatch as exc:
        raise SourceError(str(exc)) from None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        raise SourceError("git_objects_unavailable") from None


def _read_git(source, *args):
    if source is None:
        return _git(*args)
    try:
        return offline.git(source, *args)
    except (OSError, subprocess.SubprocessError):
        raise SourceError("git_member_unavailable") from None


def _pins(tree, *, extra_sources=(), source=None):
    """Require Atlas's explicit integrated revision, never accept pins from the forms."""
    read = partial(_read_git, source)
    if not re.fullmatch("[0-9a-f]{40}", tree) or read("rev-parse", "HEAD^{tree}").decode().strip() != tree:
        raise SourceError("integrated_tree_mismatch")
    # The mounted checkout already passed the stricter raw byte, index
    # and extra-file checks. Preserve the original local CLI boundary.
    if source is None and _git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("tracked_checkout_changes")
    entries = read("ls-tree", "-r", "-z", tree, "--", "nico").split(b"\0")
    unaffected = (row for row in entries if row.partition(b"\t")[2] not in _TRANSPLANT)
    if _sha(b"\0".join(unaffected)) == _EXCLUDED_PRODUCT:
        raise ValueError("fallback_checkout")
    for filename in (__file__, offline.__file__, split_policy.__file__, boundary.__file__, origins.__file__,
                     candidate.__file__, projection.__file__, diagnostic.__file__,
                     approval.__file__, observer.__file__, *extra_sources):
        path = Path(filename).resolve()
        if path.read_bytes() != read("cat-file", "blob", f"{tree}:{path.relative_to(_ROOT)}"):
            raise SourceError("reviewed_source_mismatch")
    pins = approval.candidate_pins(candidate.evaluate)
    if (pins["scope"]["receipt_version"] != candidate.RECEIPT
            or pins["scope"]["evaluator_input_version"] != candidate.INPUT):
        raise ValueError("candidate_scope_mismatch")
    return pins


def _form(tree, name, *, source=None):
    raw = _read_git(source, "cat-file", "blob", f"{tree}:{_FORMS}/{name}.json")
    return json.loads(raw, object_pairs_hook=_unique)


def prepare(tree, out):
    pins = _pins(tree)
    _private_dir(out)
    _write(out / "evidence-rubric.json", diagnostic.rubric(tree))
    for name in _DOCS:
        form = _form(tree, name)
        if name == "rubric":
            form["scope"] = pins["scope"]
            form["criteria"] = {"static_measurement": candidate.criteria()}
        else:
            form.update(pins)
        _write(out / (name + ".json"), form)


def _cases(directory, split):
    """Custodian inventory is independent of matching, parsing and predictions."""
    return _case_rows(_load(directory / (split + ".json")))


def _case_rows(rows):
    if not isinstance(rows, list):
        raise ValueError("case_list_required")
    cases = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"case_id", "family_id", "module_paths", "evidence"}:
            raise ValueError("invalid_case")
        case_id, paths, evidence = row["case_id"], row["module_paths"], row["evidence"]
        if (not isinstance(case_id, str) or case_id in cases or not isinstance(paths, list)
                or any(not projection._path(p) for p in paths) or len(set(paths)) != len(paths)):
            raise ValueError("invalid_case_inventory")
        if evidence is not None:
            # Only check export identity and inventory here. Even a projection
            # that will trigger an evaluator abstention belongs in the freeze.
            receipt, modules = evidence["receipt"], evidence["source_modules"]
            if (evidence["version"] != candidate.INPUT or receipt["version"] != candidate.RECEIPT
                    or not projection.valid_receipt(receipt, receipt["identity"])
                    or receipt["status"] != "verified" or not isinstance(modules, dict)):
                raise ValueError("invalid_private_export")
            if not modules.keys() <= set(paths):
                raise ValueError("custodian_inventory_missing_module")
        cases[case_id] = {**row, "module_paths": sorted(paths)}
    return [cases[key] for key in sorted(cases)]


_UNITS = {candidate.MODULES: "module", candidate.IMPORT_REVIEW: "module",
          candidate.LINKS: "module", candidate.INFRASTRUCTURE: "snapshot"}


def _opportunities(case, *, tree, rubric_sha256, split, units=None):
    # One review of *all* outgoing relationships per source catches a missed
    # edge without materializing a quadratic list of all possible destinations.
    # Case-level rows survive even when there is no usable projection at all.
    # Keep the projection private. A worksheet for a different case, rubric,
    # review tree or cohort cannot be reused just by retaining the case ID.
    context = [tree, rubric_sha256, split, _sha(_encode(case))]
    for path in (None, *case["module_paths"]):
        for criterion, unit in (_UNITS if units is None else units).items():
            if path is not None and unit == "snapshot":
                continue
            item = {"case_id": case["case_id"], "criterion": criterion, "path": path}
            yield {"opportunity_id": _sha(_encode([context, item])), **item, "decision_sha256": None}


def _manifest(cases, opportunities):
    return [{"case_id": case["case_id"], "family_id": case["family_id"],
             "case_sha256": _sha(_encode(case)),
             "opportunities": [item["opportunity_id"] for item in opportunities(case)]}
            for case in cases]


def _rubric(packet, tree, pins, confirmed_digest):
    """Validate the author's exact pre-prediction decision, never issue one."""
    path = packet / "rubric.json"
    if not approval._digest(confirmed_digest) or path.is_symlink() or not path.is_file():
        raise ValueError("prior_independent_rubric_required")
    raw = path.read_bytes()
    if _sha(raw) != confirmed_digest:
        raise ValueError("rubric_commitment_mismatch")
    common = approval.freeze_rubric(raw, evaluate=candidate.evaluate)
    if any(common[key] != value for key, value in pins.items()):
        raise ValueError("candidate_scope_mismatch")
    return approval._document(raw)


def _check_families(rubric, cohorts):
    """Count independent families, including no-result cases, without reading predictions."""
    minimum = rubric["criteria"]["review_protocol"]["minimum_independent_families_per_split"]
    seen = set()
    for split, rows in cohorts.items():
        families = {split_policy.family_key(row["family_id"]) for row in rows}
        if seen.intersection(families):
            raise ValueError("family_spans_splits")
        seen.update(families)
        if split != "excluded" and len(families) < (minimum[split] if isinstance(minimum, dict) else minimum):
            raise ValueError("insufficient_independent_families")


def freeze(tree, directory, out, *, packet, rubric_sha256):
    pins = _pins(tree)
    rubric = _rubric(packet, tree, pins, rubric_sha256)
    cases = {s: _cases(directory, s) for s in _SPLITS}
    _validate_split(cases, rubric)
    _private_dir(out)
    frozen = {"version": _FREEZE, "tree": tree, "pins": pins, "rubric_sha256": rubric_sha256, "manifests": {}}
    for split, rows in cases.items():
        opportunities = partial(_opportunities, tree=tree, rubric_sha256=rubric_sha256, split=split)
        manifest = _manifest(rows, opportunities)
        frozen["manifests"][split] = _sha(_encode(manifest))
        _write(out / (split + ".manifest.json"), manifest)
        if split != "excluded":
            _write(out / (split + ".blind.json"), [item for row in rows for item in opportunities(row)])
    # Written last. Keep the printed commitment under independent custody.
    _write(out / "inventory.json", frozen)
    return _sha(_encode(frozen))


def _validate_split(cases, rubric, *, origins=None):
    split_policy.partition([{"case_id": row["case_id"], "family_id": row["family_id"],
                             "requested_split": s, "evidence": row["evidence"]}
                            for s, rows in cases.items() for row in rows], origins=origins)
    _check_families(rubric, cases)


def _frozen(tree, directory, digest, packet):
    raw = (directory / "inventory.json").read_bytes()
    if _sha(raw) != digest:
        raise ValueError("inventory_commitment_mismatch")
    data = approval._document(raw)
    if (data["version"] != _FREEZE or data["tree"] != tree or data["pins"] != _pins(tree)
            or set(data["manifests"]) != set(_SPLITS)):
        raise ValueError("inventory_revision_mismatch")
    manifests = {}
    for split, expected in data["manifests"].items():
        raw = (directory / (split + ".manifest.json")).read_bytes()
        if _sha(raw) != expected:
            raise ValueError("split_manifest_changed")
        manifests[split] = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(manifests[split], list):
            raise ValueError("invalid_split_manifest")
    rubric = _rubric(packet, tree, data["pins"], data["rubric_sha256"])
    _check_families(rubric, manifests)
    return data, rubric


def _decision_commitment(cases, path, digest, opportunities):
    raw = path.read_bytes()
    if _sha(raw) != digest:
        raise ValueError("blind_commitment_mismatch")
    _validate_decisions(cases, json.loads(raw, object_pairs_hook=_unique), opportunities)
    return digest


def _validate_decisions(cases, decisions, opportunities):
    return _validate_worksheet((item for row in cases for item in opportunities(row)), decisions)


def _validate_worksheet(blanks, decisions):
    expected = {item["opportunity_id"]: item for item in blanks}
    if not isinstance(decisions, list) or len(decisions) != len(expected):
        raise ValueError("pending_blind_decisions")
    seen = set()
    for item in decisions:
        blank = expected.pop(item["opportunity_id"], None)
        if (not blank or _encode({**item, "decision_sha256": None}) != _encode(blank)
                or not approval._digest(item["decision_sha256"]) or item["decision_sha256"] in seen):
            raise ValueError("unbound_blind_decision")
        seen.add(item["decision_sha256"])
    return seen


def _boundary_rows(case, *, tree, boundary_sha256, rule):
    commitment = _sha(_encode(case))
    for edge in boundary.opportunities(rule):
        item = {"case_id": case["case_id"], "case_sha256": commitment, "criterion": boundary.VERSION, **edge}
        key = _sha(_encode([tree, boundary_sha256, "excluded", item]))
        yield {"opportunity_id": key, **item, "decision_sha256": None}


def _bind_boundary_rows(trace, blanks):
    """Rejoin by frozen descriptor. A reordered observation cannot inherit a different decision."""
    def locator(item):
        return item["source"], tuple(item["policy_lines"])

    pending = {locator(blank): blank for blank in blanks}
    for row in trace["opportunities"]:
        blank = pending.pop(locator(row), None)
        if not blank or trace["rule"] != blank["rule"]:
            raise ValueError("unbound_boundary_observation")
        fields = {k: v for k, v in blank.items() if k not in ("opportunity_id", "decision_sha256")}
        actual = {**row, "case_id": trace["case_id"], "case_sha256": trace["case_sha256"],
                  "criterion": trace["version"]}
        if _encode({k: actual[k] for k in fields}) != _encode(fields):
            raise ValueError("boundary_descriptor_mismatch")
        row["opportunity_id"] = blank["opportunity_id"]
    if pending:
        raise ValueError("missing_boundary_observation")


def _boundary_snapshot(repo, evidence, paths):
    receipt = evidence["receipt"]
    identity = receipt["identity"]
    inventory = origins.read_inventory(repo, identity["commit_sha"], identity["tree_sha"])
    if origins.inventory_digest(inventory) != receipt["facts"]["imports"]["inventory_sha256"]:
        raise ValueError("boundary_inventory_mismatch")
    groups = {p: origins._group(p, *entry) for p, entry in inventory.items()}
    if ({p for p, group in groups.items() if group == "components"} != evidence["source_modules"].keys()
            or sum(group == "unsupported" for group in groups.values()) != receipt["unsupported"]):
        raise ValueError("boundary_population_mismatch")
    outside_modules = {p for p, group in groups.items()
                       if group != "components" and inventory[p][0] != "040000"}
    return dict(origins.read_members(repo, inventory, paths, max_bytes=128 * 1024)), outside_modules


def _private_evidence_paths(args):
    """Check the custodian's workspace before reading any case or worksheet."""
    if args.repo is None or not args.repo.is_dir():
        raise ValueError("evidence_repository_required")
    repo = args.repo.resolve(strict=True)
    roots = (_ROOT, repo.parent if repo.name == ".git" else repo)
    if args.out.is_symlink() or any(args.out.resolve().is_relative_to(root) for root in roots):
        raise ValueError("private_output_must_be_outside_checkout")
    files = [args.packet / "evidence-rubric.json", args.cases / "excluded.json"]
    if args.command == "boundary-reveal":
        files.extend((args.inventory / "inventory.json", args.decisions))
    for path in files:
        target = path.resolve(strict=True)
        if (path.is_symlink() or not target.is_file() or target.stat().st_nlink != 1
                or any(target.is_relative_to(root) for root in roots)
                or (target.stat().st_mode & 0o077 and target.parent.stat().st_mode & 0o077)):
            raise ValueError("private_evidence_input_required")


def development_boundary(args):
    """Separate excluded cases only. Never open study inputs or issue an approval."""
    pins = _pins(args.integrated_tree)
    evidence_only = args.rule == diagnostic.RULE
    if evidence_only:
        expected = _encode(diagnostic.rubric(args.integrated_tree))
        if args.packet is None or args.rubric_sha256 != _sha(expected):
            raise ValueError("evidence_rubric_pin_required")
        _private_evidence_paths(args)
        path = args.packet / "evidence-rubric.json"
        if path.read_bytes() != expected:
            raise ValueError("evidence_rubric_mismatch")
    elif (args.packet is not None or args.rubric_sha256 is not None
          or (args.command == "boundary-freeze" and args.repo is not None)):
        raise ValueError("unexpected_boundary_rubric")
    cases = _cases(args.cases, "excluded")
    if not cases:
        raise ValueError("development_cases_required")
    for case in cases:
        split_policy._identifier(case["case_id"])
        split_policy._identifier(case["family_id"])
    boundary_sha256 = _sha(Path(diagnostic.__file__ if evidence_only else boundary.__file__).read_bytes())
    if evidence_only:
        opportunities = partial(diagnostic.opportunities, rubric_sha256=args.rubric_sha256)
    else:
        opportunities = partial(_boundary_rows, tree=args.integrated_tree, boundary_sha256=boundary_sha256, rule=args.rule)
    frozen = {"version": "nico.architecture-boundary-inventory.v2", "tree": args.integrated_tree,
              "pins": pins, "boundary_sha256": boundary_sha256,
              "rule": args.rule, "excluded": _manifest(cases, opportunities)}
    if evidence_only:
        frozen["rubric_sha256"] = args.rubric_sha256
    if args.command == "boundary-freeze":
        _private_dir(args.out)
        _write(args.out / "boundary.blind.json", [row for case in cases for row in opportunities(case)])
        _write(args.out / "inventory.json", frozen)
        print(_sha(_encode(frozen)))
        return
    raw = (args.inventory / "inventory.json").read_bytes()
    if _sha(raw) != args.inventory_sha256 or raw != _encode(frozen):
        raise ValueError("boundary_inventory_changed")
    decisions = _decision_commitment(cases, args.decisions, args.decisions_sha256, opportunities)
    repo = args.repo.resolve(strict=True)
    if args.out.resolve().is_relative_to(repo):
        raise ValueError("private_output_must_be_outside_checkout")
    _private_dir(args.out)
    traces = []
    for case in cases:
        if evidence_only:
            traces.append(diagnostic.review(case, opportunities(case), repo))
            continue
        trace = boundary.review(case, partial(_boundary_snapshot, repo), rule=args.rule)
        _bind_boundary_rows(trace, opportunities(case))
        traces.append(trace)
    _write(args.out / "boundary.json", {"inventory_sha256": args.inventory_sha256, "split": "excluded",
                                        "decisions_sha256": decisions, "cases": traces})


def _calibration(packet, frozen, rubric, confirmed_digest):
    """Require a pre-existing freeze before a holdout reveal. Never create one here."""
    raw = (packet / "calibration.json").read_bytes()
    if not approval._digest(confirmed_digest) or _sha(raw) != confirmed_digest:
        raise ValueError("calibration_commitment_mismatch")
    _calibration_record(raw, frozen, rubric)


def _calibration_record(raw, frozen, rubric, *, source=None):
    record = approval._document(raw)
    principals = {approval._principal(rubric["author"]), approval._principal(record["adjudicator"])}
    evidence = {record[key] for key in ("calibration_set_sha256", "holdout_sha256",
                                        "split_evidence_sha256", "adjudication_sha256")}
    if (record.keys() != _form(frozen["tree"], "calibration", source=source).keys()
            or record["version"] != approval.CALIBRATION or record["status"] != "accepted"
            or "" in principals or len(principals) != 2
            or len(evidence) != 4 or not all(approval._digest(pin) for pin in evidence)
            or approval._instant(record["frozen_at"]) >= datetime.now(timezone.utc)
            or any(record[field] is not True for field in
                   ("independently_adjudicated", "holdout_frozen", "holdout_disjoint"))
            or any(record[k] != v for k, v in frozen["pins"].items())
            or record["calibration_set_sha256"] != frozen["manifests"]["calibration"]
            or record["holdout_sha256"] != frozen["manifests"]["holdout"]
            or record["rubric_sha256"] != frozen["rubric_sha256"] or record["rubric_version"] != rubric["version"]):
        raise ValueError("frozen_calibration_mismatch")


def reveal(args):
    if args.split not in ("calibration", "holdout"):
        raise ValueError("invalid_review_split")
    frozen, rubric = _frozen(args.integrated_tree, args.inventory, args.inventory_sha256, args.packet)
    if args.split == "holdout":
        if not args.calibration_sha256:
            raise ValueError("prior_independent_calibration_freeze_required")
        _calibration(args.packet, frozen, rubric, args.calibration_sha256)
    # Do not open the other split's evidence or its decisions.
    cases = _cases(args.cases, args.split)
    opportunities = partial(_opportunities, tree=frozen["tree"], rubric_sha256=frozen["rubric_sha256"],
                            split=args.split)
    if _sha(_encode(_manifest(cases, opportunities))) != frozen["manifests"][args.split]:
        raise ValueError("frozen_cases_changed")
    decisions = _decision_commitment(cases, args.decisions, args.decisions_sha256, opportunities)
    _private_dir(args.out)
    traces = []
    for case in cases:
        trace = candidate.review(case["evidence"])
        modules = case["evidence"]["source_modules"] if case["evidence"] else {}
        missing = sorted(set(case["module_paths"]) - modules.keys())
        # Preserve the unmodified prediction for error analysis, even when
        # the independent inventory exposes a gap in the upstream projection.
        traces.append({"case_id": case["case_id"], "trace": trace, "unobserved_modules": missing,
                       "review_abstention": "inventory_gap" if missing else trace["abstention_reason"]})
    _write(args.out / "predictions.json",
           {"inventory_sha256": args.inventory_sha256, "rubric_sha256": frozen["rubric_sha256"],
            "split": args.split, "decisions_sha256": decisions,
            "calibration_sha256": args.calibration_sha256 if args.split == "holdout" else None,
            "cases": traces})


def check(args):
    frozen, rubric = _frozen(args.integrated_tree, args.inventory, args.inventory_sha256, args.packet)
    _calibration(args.packet, frozen, rubric, args.calibration_sha256)
    release = approval.read_candidate(args.packet, evaluate=candidate.evaluate,
                                      approval_sha256=args.approval_sha256)
    if (_sha(release.rubric) != frozen["rubric_sha256"] or _sha(release.calibration) != args.calibration_sha256
            or not approval.valid_candidate(release)):
        raise ValueError("candidate_validation_failed")
    print("Consistent candidate only. Independence and authorization require separate verification.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--integrated-tree", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "freeze", "reveal", "check", "boundary-freeze", "boundary-reveal"):
        sub = commands.add_parser(name)
        if name != "check":
            sub.add_argument("--out", required=True, type=Path)
        if name in ("freeze", "reveal", "boundary-freeze", "boundary-reveal"):
            sub.add_argument("--cases", required=True, type=Path)
        if name in ("boundary-freeze", "boundary-reveal"):
            sub.add_argument("--rule", choices=(boundary.RULE, boundary.BOOTSTRAP_RULE, diagnostic.RULE),
                             default=boundary.RULE)
            sub.add_argument("--packet", type=Path)
            sub.add_argument("--rubric-sha256")
        if name in ("reveal", "check", "boundary-reveal"):
            sub.add_argument("--inventory", required=True, type=Path)
            sub.add_argument("--inventory-sha256", required=True)
        if name in ("freeze", "reveal", "check"):
            sub.add_argument("--packet", type=Path, required=True)
        if name == "freeze":
            sub.add_argument("--rubric-sha256", required=True)
        if name in ("reveal", "check"):
            sub.add_argument("--calibration-sha256", required=name == "check")
        if name in ("reveal", "boundary-reveal"):
            sub.add_argument("--decisions", required=True, type=Path)
            sub.add_argument("--decisions-sha256", required=True)
        if name in ("boundary-freeze", "boundary-reveal"):
            sub.add_argument("--repo", required=name == "boundary-reveal", type=Path)
        if name == "reveal":
            sub.add_argument("--split", required=True, choices=("calibration", "holdout"))
        if name == "check":
            sub.add_argument("--approval-sha256", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.integrated_tree, args.out)
        elif args.command == "freeze":
            print(freeze(args.integrated_tree, args.cases, args.out, packet=args.packet,
                         rubric_sha256=args.rubric_sha256))
        elif args.command == "reveal":
            reveal(args)
        elif args.command in ("boundary-freeze", "boundary-reveal"):
            development_boundary(args)
        else:
            check(args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, SyntaxError,
            OverflowError, subprocess.CalledProcessError) as exc:
        # Do not echo private paths, decisions or source payloads on failure.
        reason = str(exc) if isinstance(exc, ValueError) and re.fullmatch("[a-z_]+", str(exc)) else "invalid_private_input"
        parser.error(reason)


if __name__ == "__main__":
    main()
