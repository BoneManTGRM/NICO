"""Offline evidence comparison. Reads pinned objects only. Never imports assessed code."""
from __future__ import annotations

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Use python -IB")
    # Same isolated bootstrap as the existing private preview.

    root = Path(__file__).resolve().parents[1]
    import os
    if os.getenv("DATABASE_URL"):
        raise SystemExit("An offline process without DATABASE_URL is required.")
    import importlib.machinery
    import importlib.util
    for package in ("scripts", "nico"):
        spec = importlib.machinery.ModuleSpec(package, loader=None, is_package=True)
        spec.submodule_search_locations.append(str(root / package))
        sys.modules[package] = importlib.util.module_from_spec(spec)

from nico import declared_python_measurement_v1 as m
from scripts import ordinary_first_party_conformance_v1 as preview

PLAN = Path(__file__).resolve().parents[1] / "tests/declared_python/expectations.json"
DRAFT = "425048068ae66ad27d1831c48a2215b83791bac573c4a2aa45190f1238910f0d"
SAVED = "adb7f5fe179a8f9ea0d5106945041f84d86ee4d7823bf5a461b37189e58f2b83"


def development(plan, *, holdout=False):
    _, rules = m.scope._local_scan_scope()
    m.require(plan["version"] == m.VERSION and [r["rule"] for r in rules] == plan["order"])
    modules = {m.SOURCE, "nico/__init__.py", *(r["target"] for r in rules)}
    cases = {}
    for name, source, pattern in plan["offline_holdout" if holdout else "development"]:
        raw = None if source is None else source.encode()
        pin = sha256(raw or b"").hexdigest()
        if name == "stale-source-digest":
            pin = sha256(b"another revision").hexdigest()
        result = m.observe(raw, pin, rules, modules)
        rows = result["rules"]
        if name == "documented-exclusion-lab-only":
            lab = dict(rules[-1], applicability="excluded", exceptions=["explicit_scope_exclusion"])
            rows[-1] = m._reconcile(lab, None, None)
        if name == "checker-disagreement-on-store":
            primary = list(m._primary(raw, rules, modules, None))
            other = m._secondary(raw, rules)
            other[-1].update(lines=[1], outcome="pass")
            rows[-1] = m._reconcile(rules[-1], primary[-1], other[-1])
        wanted = [plan["legend"][letter] for letter in pattern]
        actual = [row["outcome"] for row in rows]
        differences = [r["rule"] for r in rows if r["reason"] == "disagreement"]
        cases[name] = dict(outcomes=actual, disagreements=differences, **m.counts(rows))
        if actual != wanted or differences != (["scan-store-required"] if name.startswith("checker-") else []):
            raise ValueError((name, wanted, rows))
    return cases


def gate_matrix():
    count = 0
    for pattern in product(m.OUTCOMES, repeat=4):
        rows = [{"outcome": x} for x in pattern]
        denominator = 4 - pattern.count("not_applicable")
        for flags in product((False, True), repeat=5):
            kwargs = dict(zip(("qualified", "adopted", "scope_verified", "current", "reconciled"), flags))
            result = m.measure(rows, **kwargs)
            if all(flags) and denominator and "unresolved" not in pattern:
                m.require(result == 100 * pattern.count("pass") / denominator)
            else:
                m.require(result is None)
            count += 1
    return count


def saved_case(repo, draft, saved):
    raw = saved.read_bytes()
    m.require(sha256(raw).hexdigest() == SAVED)
    original = json.loads(raw)
    commit, tree = original["commit_sha"], original["tree_sha"]
    _, rules = preview._draft(draft, DRAFT, commit, tree)
    m.require(original["policy_sha256"] == DRAFT and original["run_id"] is None
              and original["evidence_ledger_id"] is None and original["mode"] == "offline_unsigned"
              and original["repository"] == m.git._NICO and original["score_effect"] == "none")
    inventory = m.git.read_inventory(repo, commit, tree)
    m.require(m.git.inventory_digest(inventory) == original["inventory_sha256"])
    python = {path for path, entry in inventory.items() if path.endswith(".py")
              and m.git._group(path, *entry) == "components"}
    body, pins = m.members(repo, inventory, rules, python, {"ambiguous": []})
    m.require(pins == original["members"])
    result = m.observe(body, pins[m.SOURCE]["sha256"], rules, python)
    for old, rule, row in zip(original["rules"], rules, result["rules"], strict=True):
        m.require(old["rule"] == rule and old["lines"] == row["lines"]
                  and old["outcome"] == row["outcome"])
    m.require(not result["disagreements"] and result["verified"] == original["verified"])
    return dict(result, mode="saved_unsigned_development", original_sha256=SAVED, commit=commit,
                tree=tree, unique_case=[pins[p]["blob"] for p in (m.SOURCE, m.scope._WITNESS)],
                source_sha256=pins[m.SOURCE]["sha256"], declaration_sha256=DRAFT, score=None)


def readback(path):
    """Inspect unsigned table fragments. No run, grant, report or seal is created."""
    from io import BytesIO
    from nico import comprehensive_report_package as package
    from nico import declared_python_report_v1 as display
    from nico import ordinary_first_party_policy_v1 as prior
    from pypdf import PdfReader
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph

    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    m.require(digest == "e0a25ceb767f359023ac54330afae3f1ab6376efc9b5a1d5aaf3424416b07463")
    case = json.loads(raw)["case"]
    m.require(case["original_sha256"] == SAVED and case["score"] is None)
    table = display.projection(dict(case, source=m.SOURCE, version=m.VERSION, digest=digest))
    stage = dict(stage_id=prior._STAGE, structured_tables=[table])
    rows = display.retained_projection(table)["rows"]
    editions = {}
    for locale, spanish in (("en", False), ("es-MX", True)):
        buf = BytesIO()
        notice = "Fragmento local sin firma" if spanish else "Unsigned offline fragment"
        content = package._source_pdf_tables(stage, spanish=spanish, width=430)
        SimpleDocTemplate(buf, invariant=1).build([Paragraph(notice, getSampleStyleSheet()["Normal"]), *content])
        pdf = PdfReader(BytesIO(buf.getvalue()), strict=True)
        prior.verify_retained(pdf, rows, locale)
        for altered, language in ((rows, "en" if spanish else "es-MX"),
                                  (rows[:-1] + [[rows[-1][0], "0" * 64]], locale)):
            try:
                prior.verify_retained(pdf, altered, language)
            except ValueError:
                continue
            raise ValueError("altered_disclosure_accepted")
        editions[locale] = dict(rows=len(rows), unsigned_fragment_sha256=sha256(buf.getvalue()).hexdigest(),
                                wrong_locale_denied=True, altered_digest_denied=True)
    return editions


def contract():
    import runpy
    import unittest

    tests = runpy.run_path(str(PLAN.with_name("test_release_contract.py")))
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(tests["ReleaseContract"])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    m.require(result.wasSuccessful())
    from nico import declared_python_policy_v1 as policy

    return dict(tests=result.testsRun, evaluator_sha256=policy.evaluator_digest(),
                population_sha256=m.population(m.scope._local_scan_scope()[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("development", "offline_holdout", "saved", "readback", "contract"))
    for field in ("repo", "draft", "evidence"):
        parser.add_argument("--" + field, type=Path)
    args = parser.parse_args()
    raw = PLAN.read_bytes()
    output = dict(phase=args.phase, version=m.VERSION, plan_sha256=sha256(raw).hexdigest())
    if args.phase == "contract":
        output.update(contract())
    elif args.phase == "readback":
        if not args.evidence:
            parser.error("Readback requires --evidence with the pinned saved-phase output")
        output["unsigned_fragments"] = readback(args.evidence)
    elif args.phase == "saved":
        if not all((args.repo, args.draft, args.evidence)):
            parser.error("Saved comparison requires --repo, --draft and --evidence")
        output["case"] = saved_case(args.repo, args.draft, args.evidence)
    else:
        output["cases"] = development(json.loads(raw), holdout=args.phase == "offline_holdout")
        if args.phase == "development":
            output["arithmetic_patterns"] = gate_matrix()
    print(json.dumps(output, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
