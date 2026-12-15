"""Excluded-case evidence inventory. No score, policy installation or study access."""
from collections import Counter

from nico import ordinary_architecture_evaluator_v1 as projection_check
from nico.repository_snapshot import repository_snapshot_id
from nico.self_serve_candidate.run_identity import is_canonical_run_id
from scripts import ordinary_architecture_origins as origins

RULE = "nico.ordinary-architecture-evidence.v1"

# Applicability is about an observation within the eligible population. It
# says nothing about whether a restriction was met or the design is sound.
_CRITERIA = {
    "module_inventory": "all eligible source modules",
    "python_import_bases": "eligible Python modules, including those with zero sites",
    "python_origin_resolution": "observed Python imports and detected dynamic loading",
    "js_ts_import_sites": "eligible JavaScript and TypeScript modules, lexical sites only",
    "js_ts_resolution": "observed JavaScript and TypeScript import sites",
    "deployment_declarations": "recognized infrastructure declarations only",
}


def rubric(tree):
    return {"version": RULE, "tree": tree, "repository": origins._NICO,
            "input": projection_check.INPUT, "receipt": projection_check.RECEIPT,
            "split": "excluded", "score_effect": "none", "criteria": dict(_CRITERIA),
            "states": {"applicable": "observed within scope, including zero observations",
                       "inapplicable": "verified empty population for this criterion",
                       "missing": "unavailable, incomplete or unsupported evidence"}}


def opportunities(case, *, rubric_sha256):
    case_digest = origins._digest(case)
    for criterion in _CRITERIA:
        descriptor = {"case_id": case["case_id"], "case_sha256": case_digest,
                      "rule": RULE, "rubric_sha256": rubric_sha256, "criterion": criterion}
        yield {**descriptor, "opportunity_id": origins._digest(descriptor), "decision_sha256": None}


def _observations(evidence, declared, repo):
    receipt = evidence["receipt"]
    identity, facts = receipt["identity"], receipt["facts"]
    run, repository = identity["run_id"], identity["repository"]
    commit, tree = identity["commit_sha"], identity["tree_sha"]
    # Check scope before reading Git. Reproduce the eligible population and
    # original sites. This cannot authenticate an export or its custodian.
    origins._receipt(evidence, commit, tree)
    if not is_canonical_run_id(run) or identity["snapshot_id"] != repository_snapshot_id(run, repository):
        raise ValueError("evidence_identity_mismatch")
    modules, python, _ = projection_check._verified_input(evidence)
    inventory = origins.read_inventory(repo, commit, tree)
    origins._protected_targets(evidence, *origins._reproduce(repo, inventory, receipt))
    source = {k: identity[k] for k in ("run_id", "repository", "snapshot_id", "commit_sha", "tree_sha")}
    source.update(input_sha256=origins._digest(evidence), receipt_sha256=receipt["digest"],
                  observation_sha256=facts["observation_sha256"], scope_sha256=facts["scope_sha256"],
                  members_sha256=facts["members_sha256"], inventory_sha256=facts["imports"]["inventory_sha256"],
                  sites_sha256=facts["imports"]["sites_sha256"], unsupported=receipt["unsupported"])
    # An unexplained discrepancy with the independent population must not
    # turn an omitted language into an empty, inapplicable population.
    outside = {p for p, entry in inventory.items() if entry[0] != "040000"
               and origins._group(p, *entry) != "components"}
    source["declared_outside_population"] = len(outside.intersection(declared))
    unobserved = sorted(set(declared) - modules.keys() - outside)
    if unobserved:
        return source, "unknown", unobserved, {}

    web = len(modules) - len(python)
    profile = "mixed" if web and python else "python" if python else "javascript-typescript"
    counts = Counter()
    for row in evidence["import_classifications"]:
        key = row["classification"] if row["source"] in python else "lexical"
        counts[key] += row["observations"]
    lexical = counts["lexical"]
    static = facts["interactions"]["import"] - lexical
    dynamic = sum(len(lines) for lines in facts["imports"]["dynamic"].values())
    unresolved = counts["unresolved"]
    infrastructure = facts["declared_infrastructure"]

    def observed(population, **measures):
        if not population:
            return {"status": "inapplicable", "reason": "no_eligible_subjects", "population": 0}
        return {"status": "applicable", "reason": "static_observation",
                "population": population, **measures}

    rows = {
        "module_inventory": observed(len(modules), python=len(python), javascript_typescript=web),
        "python_import_bases": observed(len(python), sites=static),
        "python_origin_resolution": observed(static + dynamic, internal=counts["verified_internal"],
                                              external=counts["verified_external"],
                                              unresolved=unresolved, dynamic=dynamic),
        "js_ts_import_sites": observed(web, sites=lexical),
        "js_ts_resolution": observed(lexical),
        "deployment_declarations": observed(infrastructure),
    }
    if unresolved or dynamic:
        rows["python_origin_resolution"].update(status="missing", reason="unresolved_or_dynamic")
    if lexical:
        rows["js_ts_resolution"].update(status="missing", reason="lexical_sites_only")
    return source, profile, [], rows


def review(case, blanks, repo):
    if case["evidence"] is None:
        source, profile, gaps, rows = None, "unknown", case["module_paths"], {}
    else:
        source, profile, gaps, rows = _observations(case["evidence"], case["module_paths"], repo)
    fallback = {"status": "missing", "reason": "inventory_gap" if source else "projection_unavailable"}
    results = [{**{k: v for k, v in item.items() if k != "decision_sha256"},
                **rows.get(item["criterion"], fallback)} for item in blanks]
    return {"case_id": case["case_id"], "rule": RULE, "score_effect": "none", "control_value": None,
            "source": source, "eligible_module_profile": profile, "unobserved_modules": gaps,
            "opportunities": results}
