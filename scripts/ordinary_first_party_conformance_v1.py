"""Offline only. Compare the unsigned NICO local-scan declaration with exact Git objects.

Run with python -IB from the trusted tool checkout. The input Git store supplies
data only. There is no reviewer session, protected receipt, or scoring adapter.
"""
import argparse
from collections import Counter
from hashlib import sha256
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys


def _offline_imports():
    # nico.__init__ installs the hosted application. Expose only the trusted
    # package directories in this isolated process, never the assessed tree.
    if not sys.flags.isolated or not sys.dont_write_bytecode or os.getenv("DATABASE_URL"):
        raise SystemExit("Use python -IB in an offline environment without DATABASE_URL.")
    for name in ("nico", "scripts"):
        if name in sys.modules:
            raise SystemExit("A fresh offline process is required.")
        spec = importlib.machinery.ModuleSpec(name, loader=None, is_package=True)
        spec.submodule_search_locations.append(str(Path(__file__).resolve().parents[1] / name))
        sys.modules[name] = importlib.util.module_from_spec(spec)


if __name__ == "__main__":
    _offline_imports()

from nico import ordinary_direct_imports_v1 as direct
from nico import ordinary_direct_policy_v1 as policy
from scripts import ordinary_architecture_origins as git
from scripts import ordinary_direct_policy_release_v1 as release


SCHEMA = "nico.first-party.direct-python-evidence.v1"
ANALYZER = "nico.first-party.direct-python.v1"
OUTCOMES = {"verified_conformance": "pass", "verified_violation": "violation",
            "unknown": "unknown", "not_applicable": "not_applicable"}


def _draft(path, expected, commit, tree):
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsigned_draft_required")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if not raw or len(raw) > 65536 or sha256(raw).hexdigest() != expected:
        raise ValueError("draft_digest_mismatch")
    # _scope checks the exact authored components and all four ordered rules.
    # Never promote complete=false into a signed declaration, even transiently.
    header = release._scope(raw)
    documents = raw.split(b"\n")[1:]
    if (header.keys() != policy._HEADER or header["version"] != policy.VERSION
            or header["profile"] != policy.PROFILE or header["policy_version"] != "draft1"
            or header["repository"] != git._NICO or header["commit_sha"] != commit
            or header["tree_sha"] != tree or header["complete"] is not False
            or any(header[k] is not None for k in ("authority", "valid_from", "valid_until"))
            or type(header["rule_count"]) is not int or header["rule_count"] != len(documents)
            or not documents):
        raise ValueError("wrong_unsigned_scope")
    return policy._population(header, documents, expected)


def _statements(source, raw, python, binding):
    # Reproduce the original sites, then let the boundary reader independently
    # reconcile the complete alias multiset. Never resolve imports via sys.path.
    dynamic = []
    sites = Counter(git._locations(source, raw.decode("utf-8"), dynamic))
    if (sum(sites.values()) > direct._MAX_SITES or len(dynamic) > direct._MAX_SITES
            or any(len(base) >= 256 for _, base in sites)):
        raise ValueError("incomplete_sites")
    rows = [[source, line, base, count] for (line, base), count in sorted(sites.items())]
    facts = {"imports": dict(binding, sites_sha256=git._digest(rows))}
    classified, _, _ = direct.projection._import_projection(None, facts, python, rows)
    locations = {(row["line"], row["base"]): row for row in classified}
    statements, dynamic = direct._statements(raw, locations, dynamic)
    if len(dynamic) > direct._MAX_SITES:
        raise ValueError("incomplete_dynamic_sites")
    return statements, dynamic


def _observe(rules, inventory, bodies, python, binding, scan):
    packages = {pkg for rule in rules for p in (rule["source"], rule["target"])
                for pkg in direct._packages(p)}
    index = direct._index(inventory, packages)
    for rule in rules:
        paths = (rule["source"], rule["target"])
        if any(p not in bodies or p not in python for p in paths):
            yield direct._result("direct_source_unverified")
        elif rule["applicability"] == "excluded" and rule["exceptions"] == ["explicit_scope_exclusion"]:
            yield direct._result("declared_exclusion", "not_applicable")
        elif scan is None or rule["applicability"] != "applies":
            yield direct._result("direct_capture_incomplete")
        elif not all(direct._explicit(p, index, inventory, python, binding) for p in paths):
            yield direct._result("direct_package_ambiguous")
        else:
            statements, dynamic = scan
            observed = direct._match(rule, statements, dynamic, None)
            # This draft cannot earn a pass from a partial view. A witnessed
            # prohibited edge is already a violation, even without a cycle.
            if observed["state"] == "verified_conformance" and (dynamic or observed["uncertain_lines"]):
                observed.update(state="unknown", reason="direct_dynamic" if dynamic else "direct_site_uncertain")
            yield observed


def _counts(rows):
    tally = Counter(row["outcome"] for row in rows)
    counts = {key: tally[key] for key in OUTCOMES.values()}
    applicable = len(rows) - counts["not_applicable"]
    verified = counts["pass"] + counts["violation"]
    availability = "unavailable" if not verified else "partial" if counts["unknown"] else "complete"
    return dict(counts=counts, applicable=applicable, verified=verified, availability=availability)


def collect(*, repo, commit, tree, inventory_sha256, draft, draft_sha256):
    name, rules = _draft(draft, draft_sha256, commit, tree)
    inventory = git.read_inventory(repo, commit, tree)
    if git.inventory_digest(inventory) != inventory_sha256:
        raise ValueError("inventory_digest_mismatch")
    boundary = direct.boundary
    if inventory.get(release._WITNESS) != ("100644", release._WITNESS_BLOB):
        raise ValueError("wrong_authored_witness")
    paths = {release._WITNESS, release._SOURCE, "nico/__init__.py", *(r["target"] for r in rules)}
    regular = {p for p in paths if p in inventory and inventory[p][0] in git._REGULAR}
    bodies = dict(git.read_members(repo, inventory, regular, max_bytes=direct.MAX_SOURCE_BYTES))
    members = {p: dict(blob=inventory[p][1], sha256=sha256(raw).hexdigest()) for p, raw in bodies.items()}
    if members[release._WITNESS]["sha256"] != boundary.POLICY_SHA256:
        raise ValueError("wrong_authored_witness")
    python = {p for p, entry in inventory.items() if p.endswith(".py")
              and git._group(p, *entry) == "components"}
    # No external origin attestation exists here. Only explicit local packages
    # can resolve. The matcher separately checks possible alternative spellings.
    binding = dict(origin_sha256=None, ambiguous=[], shadowed=[])
    try:
        scan = _statements(release._SOURCE, bodies[release._SOURCE], python, binding)
    except (KeyError, ValueError, SyntaxError, OverflowError, RecursionError):
        scan = None
    capture = dict(source=release._SOURCE, complete=scan is not None)
    if scan is not None:
        statements, dynamic = scan
        capture.update(sites_sha256=git._digest(scan), alias_count=sum(s["observations"] for s in statements),
                       dynamic_lines=dynamic, unresolved_lines=sorted({
                           s["line"] for s in statements if s["classification"] == "unresolved"}))
    intent = {r["base"]: r for r in boundary.opportunities()}
    rows = []
    observations = _observe(rules, inventory, bodies, python, binding, scan)
    for rule, result in zip(rules, observations, strict=True):
        witness = intent[rule["base"]]
        if any(rule[key] != witness[key] for key in ("source", "target", "obligation")):
            raise ValueError("witness_scope_mismatch")
        # Commit to all matched sites without retaining source or unrelated names.
        sites = result.pop("sites")
        row = dict(rule=rule, outcome=OUTCOMES[result.pop("state")],
                   witness_lines=witness["policy_lines"], sites_sha256=git._digest(sites), **result)
        rows.append(row)
    return dict(schema=SCHEMA, mode="offline_unsigned", independent=False, score_effect="none",
                run_id=None, evidence_ledger_id=None, repository=git._NICO, commit_sha=commit,
                tree_sha=tree, inventory_sha256=inventory_sha256, policy=name, policy_sha256=draft_sha256,
                profile=policy.PROFILE, witness=release._WITNESS, members=members, scan=capture,
                analyzer=ANALYZER, matcher_sha256=sha256(Path(direct.__file__).read_bytes()).hexdigest(),
                rules=rows, **_counts(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-unsigned", required=True, action="store_true")
    for name in ("repo", "draft", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("commit", "tree", "inventory-sha256", "draft-sha256"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    from scripts import ordinary_first_party_preview_v1 as preview

    try:
        record = collect(repo=args.repo, commit=args.commit, tree=args.tree, draft=args.draft,
                         inventory_sha256=args.inventory_sha256, draft_sha256=args.draft_sha256)
        raw = git._encode(record)
        digest = sha256(raw).hexdigest()
        html = preview.render(record, digest).encode("utf-8")
        args.out.mkdir(mode=0o700)
        (args.out / "evidence.json").write_bytes(raw)
        (args.out / "preview.html").write_bytes(html)
        print(digest, "evidence.json")
        print(sha256(html).hexdigest(), "preview.html")
    except ValueError as exc:
        # Only display fixed diagnostics, never input paths, JSON or source.
        if str(exc) in {"unsigned_draft_required", "draft_digest_mismatch", "wrong_unsigned_scope",
                        "snapshot_tree_mismatch", "snapshot_git_read_failed", "inventory_digest_mismatch",
                        "snapshot_missing_blob", "snapshot_member_too_large", "wrong_authored_witness",
                        "witness_scope_mismatch", "unsigned_projection_mismatch"}:
            parser.exit(1, f"Unsigned evidence unavailable ({exc}).\n")
        parser.exit(1, "Unsigned evidence unavailable. Check the declaration and Git object identities.\n")
    except (OSError, TypeError, KeyError, AttributeError, RecursionError):
        parser.exit(1, "Unsigned evidence unavailable. Check the Git objects, draft, pins and output location.\n")


if __name__ == "__main__":
    main()
