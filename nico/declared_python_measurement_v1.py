"""First-party, static, direct dependency measurement. No policy installation here."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import warnings

from nico import declared_python_countercheck_v1 as lexical
from nico import ordinary_direct_imports_v1 as direct
from scripts import ordinary_architecture_origins as git
from scripts import ordinary_direct_policy_release_v1 as scope

VERSION = "nico.declared-python.v1"
SOURCE = scope._SOURCE
WITNESS_LINES = (166, 169, 167, 168)
OUTCOMES = ("pass", "violation", "unresolved", "not_applicable")
_FIELDS = ("lines", "uncertain_lines", "dynamic_lines")


def require(ok):
    if not ok:
        raise ValueError("declared_python_evidence_unverified")


def population(rules):
    """No implicit exceptions or expansion of the fixed signed-off map."""
    components, expected = scope._local_scan_scope()
    require(len(rules) == len(expected) == 4)
    for rule, fixed in zip(rules, expected, strict=True):
        require(all(rule[k] == v for k, v in fixed.items()))
    return git._digest([VERSION, components, expected, scope._WITNESS_BLOB, WITNESS_LINES])


def members(store, inventory, rules, python, binding):
    """Prove both endpoints and the package marker even for an absent edge."""
    population(rules)
    index = direct._index(inventory, ["nico"])
    paths = {SOURCE, *(r["target"] for r in rules)}
    require(all(p in python and inventory[p][0] in git._REGULAR
                and direct._explicit(p, index, inventory, python, binding) for p in paths))
    require(inventory[scope._WITNESS] == ("100644", scope._WITNESS_BLOB))
    bodies = dict(git.read_members(store, inventory, paths | {"nico/__init__.py", scope._WITNESS},
                                   max_bytes=direct.MAX_SOURCE_BYTES))
    pins = {p: dict(blob=inventory[p][1], sha256=sha256(body).hexdigest()) for p, body in bodies.items()}
    require(pins[scope._WITNESS]["sha256"] == direct.boundary.POLICY_SHA256)
    return bodies[SOURCE], pins


def _primary(raw, rules, python, protected):
    # Preserve the existing observation and membership checks. A release must
    # use the actual run's classified import multiset, never a regenerated receipt.
    if protected is None:
        from scripts.ordinary_first_party_conformance_v1 import _statements

        statements, dynamic = _statements(SOURCE, raw, python, dict(
            origin_sha256=None, ambiguous=[], shadowed=[]))
    else:
        evidence, inventory = protected
        observed = direct.observe(rules, evidence, inventory, {SOURCE: raw})
        require(all(row["reason"] in ("confirmed_import", "verified_static_absence",
                                      "direct_site_uncertain", "direct_dynamic") for row in observed))
        rows = {(s["line"], s["base"]): s for s in evidence["import_classifications"]
                if s["source"] == SOURCE}
        recorded = evidence["receipt"]["facts"]["imports"]["dynamic"].get(SOURCE, [])
        statements, dynamic = direct._statements(raw, rows, recorded)

    # Extend only this version to allow an equivalent, proven package-relative
    # base. Parent/member syntax remains ambiguous even when the name matches.
    for site in statements:
        if site["base"].startswith(".") and site["classification"] == "verified_internal":
            site["base"] = direct._module(site["target"])
    for rule in rules:
        row = direct._match(rule, statements, dynamic, None)
        if row["state"] == "verified_conformance" and (row["uncertain_lines"] or dynamic):
            row["state"] = "unknown"
        outcome = {"verified_conformance": "pass", "verified_violation": "violation",
                   "unknown": "unresolved"}[row["state"]]
        yield dict(rule=rule["rule"], outcome=outcome,
                   **{key: sorted(set(row[key])) for key in _FIELDS})


def _secondary(raw, rules):
    return [dict(row, outcome=lexical.verdict(row, rule["obligation"]))
            for row, rule in zip(lexical.inspect_source(raw, rules), rules, strict=True)]


def _finding(rule, outcome, reason, lines=()):
    return dict(rule=rule["rule"], outcome=outcome, reason=reason, lines=list(lines))


def _reconcile(rule, first, second):
    if (rule["applicability"], rule["exceptions"]) == ("excluded", ["explicit_scope_exclusion"]):
        # Exercised by the laboratory contract only. population() forbids
        # introducing an exclusion to the release's four applicable rules.
        return _finding(rule, "not_applicable", "excluded")
    require(rule["applicability"] == "applies" and rule["exceptions"] == [])
    if first != second or first["rule"] != rule["rule"]:
        return _finding(rule, "unresolved", "disagreement")
    if first["outcome"] == "unresolved":
        key = "dynamic" if first["dynamic_lines"] else "ambiguous"
        return _finding(rule, "unresolved", key, first["dynamic_lines"] or first["uncertain_lines"])
    return _finding(rule, first["outcome"], "present" if first["lines"] else "absent", first["lines"])


def observe(raw, source_sha256, rules, python, *, protected=None):
    """Counts and site commitments only. A caller cannot supply verdicts."""
    population(rules)
    first = second = None
    reason = "missing"
    if type(raw) is bytes and len(raw) <= direct.MAX_SOURCE_BYTES:
        if sha256(raw).hexdigest() != source_sha256:
            reason = "stale"
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                try:
                    first = list(_primary(raw, rules, python, protected))
                except direct._UNAVAILABLE:
                    pass
                try:
                    second = _secondary(raw, rules)
                except direct._UNAVAILABLE:
                    pass
            if (first is None) != (second is None):
                reason = "disagreement"
    if first is None or second is None:
        rows = [_finding(rule, "unresolved", reason) for rule in rules]
    else:
        rows = [_reconcile(*triple) for triple in zip(rules, first, second, strict=True)]
    return dict(rules=rows, checks=[git._digest(r) if r is not None else None for r in (first, second)],
                disagreements=[r["rule"] for r in rows if r["reason"] == "disagreement"],
                **counts(rows))


def counts(rows):
    tally = Counter(row["outcome"] for row in rows)
    require(tally.keys() <= set(OUTCOMES))
    return dict(counts={k: tally[k] for k in OUTCOMES},
                verified=tally["pass"] + tally["violation"],
                applicable=len(rows) - tally["not_applicable"])


def measure(rows, *, qualified, adopted, scope_verified, current, reconciled):
    """Pure arithmetic. Only the release adapter may establish these gates."""
    if not all(v is True for v in (qualified, adopted, scope_verified, current, reconciled)):
        return None
    summary = counts(rows)
    if summary["verified"] != summary["applicable"] or not summary["verified"]:
        return None
    return 100 * summary["counts"]["pass"] / summary["verified"]
