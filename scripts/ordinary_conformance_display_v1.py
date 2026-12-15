"""Private, in-memory display only. Input: direct, already custody-validated preview.
Not a verifier of authenticity. No serialized inputs, external presentation or issuance.
The caller retains custody and must not substitute a user-provided dictionary.
"""
from hashlib import sha256
import json
import re
from types import MappingProxyType

from nico import ordinary_direct_policy_v1 as direct
from scripts import ordinary_continuity_source_v1 as continuity

_PREVIEW = "nico.ordinary-architecture-conformance.preview.v1"
_DISPLAY = "nico.ordinary-architecture-conformance.display.v4"
_DECISIONS = "nico.ordinary-architecture-conformance.decisions.v2"
_DIRECT_FINDING = "nico.ordinary-architecture-conformance.direct-finding.v1"
_RULES = ("nico.scan-service-cli-boundary.v1", "nico.report-bootstrap-source.v1")
_POLICY = "b69531b3ca8b1e45d2fb06e8a2fba572549b80b39e9d4601f594e393d5bfdb63"
_PREREQS = (
    ("source_rule", _POLICY),
    ("source_redirect", "4422d2d70ab6d34a8e68346d4b7e6c3b372766daba61f38b2735452eac395b6b"),
    ("source_fresh", "6c23dd003d217883dd77c8c7fedeffc875a03952db20bdae87c7920e408b8680"),
    ("source_intake", "81b253b2f576f9372313b696f19a2ffa901ada6cf81a69ccdba1727efb48ad72"),
)
_UNAVAILABLE = frozenset((
    "projection_unavailable", "other_repository", "snapshot_or_population_mismatch",
    "git_member_mismatch",
    "protected_input_or_git_replay_failed",
))


def _require(condition):
    if not condition:
        raise ValueError("preview_display_unavailable")


def _fixed_rows():
    # Mirror only the reviewed v1 public rule descriptors; never infer new rules.
    policy = dict(rule=_RULES[0], policy="tests/test_local_governance_service.py",
                  policy_sha256="c05d17684f9f420a78dae95047c232395348dbf5dd7a29406eb74fd8efabca4e",
                  source="nico/local_scan_service.py")
    for base, member, lines in (("nico.cli", None, [165, 166]),
                                ("nico.local_governance_service", "decide_action", [167]),
                                ("nico.local_store", "LocalStore", [168]),
                                ("nico.local_runtime_config", "DB_PATH", [169])):
        yield dict(policy, base=base, target=base.replace(".", "/") + ".py",
                   policy_lines=lines, required_member=member,
                   obligation="require" if member else "forbid")
    policy = dict(rule=_RULES[1], policy="tests/test_final_report_worker_bootstrap_and_diagnostics_v2.py",
                  policy_sha256="7c8d2aee4ba4343195455844aaae22b306a159602680b226a876ec0ea12139dd")
    web = "nico/api/spanish_final_report_bootstrap.py"
    worker = "nico/api/final_report_worker_bootstrap.py"
    for offset, module in enumerate(("comprehensive_final_report_process_isolation_v1",
                                     "comprehensive_final_report_process_isolation_hardening_v2",
                                     "comprehensive_production_proof_lifecycle_v1")):
        item = dict(policy, base="nico." + module, target="nico/" + module + ".py",
                    marker="install_" + module)
        yield dict(item, source=web, policy_lines=[88 + offset], obligation="require")
        yield dict(item, source=worker, policy_lines=[30 + offset], obligation="forbid")
    yield dict(policy, source=web, policy_lines=[92], obligation="forbid",
               marker="final_report_worker_bootstrap", target=worker, base=None)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode("utf-8")).hexdigest()


def _immutable(value):
    """Freeze only the allowlisted, canonical decision record."""
    if isinstance(value, dict):
        return MappingProxyType({key: _immutable(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_immutable(item) for item in value)
    return value


def _rows(value, count):
    _require(type(value) is list and len(value) == count and all(type(x) is dict for x in value))
    return value


def _status(rule, reason):
    required = rule["obligation"] == "require"
    if reason == "single_file_no_layer_rule":
        return "not_applicable"
    if reason in ("rule_or_endpoint_unverified", "package_ambiguous"):
        return "unknown"
    if rule["rule"] == _RULES[0]:
        if reason in ("ambiguous_form_or_literal_disagreement", "dynamic_import_uncertainty"):
            return "unknown"
        _require(reason in ("confirmed_import", "verified_static_absence"))
        present = reason == "confirmed_import"
    else:
        if reason == "indirect_import_uncertainty" or (required and reason == "installer_syntax_unconfirmed"):
            return "unknown"
        _require(reason in ("verified_literal_absence",
                            "static_import_and_call_syntax" if required else "forbidden_source_literal"))
        present = reason != "verified_literal_absence"
    return "pass" if present == required else "fail"


_STATES = {"pass": "verified_conformance", "fail": "verified_violation",
           "unknown": "unknown", "not_applicable": "not_applicable"}


def _hash(value):
    return type(value) is str and bool(re.fullmatch("[0-9a-f]{64}", value) and value.strip("0"))


def _locations(values):
    _require(type(values) is list and all(type(n) is int and n > 0 for n in values)
             and values == sorted(values))
    return tuple(values)


def _observations(group, expected):
    _require(group["rule"] == expected[0]["rule"])
    output = []
    for row, descriptor in zip(_rows(group["observations"], len(expected)), expected, strict=True):
        identity = _digest([_PREVIEW, descriptor])
        _require(row["scope"] == "static_source" and row["id"] == identity and _hash(row["opportunity_id"])
                 and type(row["rule"]) is dict and row["rule"] == descriptor)
        reason = row["reason"]
        _require(type(reason) is str)
        status = _status(descriptor, reason)
        _require(row["status"] == status)
        locations = {key: _locations(row[key]) for key in (
            "lines", "dynamic_lines", "unresolved_lines", "uncertain_lines", "syntax_lines", "literal_lines",
            "import_lines", "direct_call_lines", "corroborated_call_lines")}
        literal = row["literal_present"]
        if literal is None:
            _require(status in ("unknown", "not_applicable") and not locations["literal_lines"])
        else:
            _require(literal is bool(locations["literal_lines"]))
        members = row["member_sha256"]
        _require(type(members) is dict and all(_hash(pin) for pin in members.values()))
        source, target, policy = (members.get(descriptor[k]) for k in ("source", "target", "policy"))
        package = members.get("nico/__init__.py")
        standalone = None
        if status == "not_applicable":
            _require(len(members) == 1 and not any(locations.values()))
            standalone, = members.items()
        if status in ("pass", "fail"):
            literal_only = descriptor["rule"] == _RULES[1] and descriptor["obligation"] == "forbid"
            _require(source and (literal_only or target and package) and policy == descriptor["policy_sha256"])
            _require(bool(locations["lines"]) is literal
                     and literal == (reason not in ("verified_static_absence", "verified_literal_absence")))
            _require(not (locations["dynamic_lines"] or locations["uncertain_lines"])
                     or status == "fail" and descriptor["obligation"] == "forbid")
        if reason == "confirmed_import":
            _require(set(locations["lines"]) <= set(locations["syntax_lines"]) & set(locations["literal_lines"]))
        if reason == "static_import_and_call_syntax":
            _require(locations["import_lines"] and locations["corroborated_call_lines"]
                     and set(locations["corroborated_call_lines"]) <= set(locations["direct_call_lines"]))
        if reason == "dynamic_import_uncertainty":
            _require(locations["dynamic_lines"])
        if reason == "indirect_import_uncertainty":
            _require(locations["dynamic_lines"] or locations["uncertain_lines"])
        output.append(dict(id=identity, opportunity_id=row["opportunity_id"], state=_STATES[status],
                           reason=reason, rule=descriptor, package_sha256=package,
                           source_sha256=source, target_sha256=target, observed_policy_sha256=policy,
                           literal_present=literal, standalone=standalone, **locations))
    counts = group["counts"]
    _require(type(counts) is dict and all(type(n) is int for n in counts.values())
             and counts == {status: sum(item["state"] == state for item in output)
                            for status, state in _STATES.items()})
    return output


def _prerequisites(items):
    output = []
    for row, (name, pin) in zip(_rows(items, 4), _PREREQS, strict=True):
        _require(row["predicate"] == name and row["scope"] == "reviewed_bytes_only"
                 and row["policy_sha256"] == _POLICY and row["locations"] == continuity.LOCATIONS[name]
                 and row["status"] == "verified" and row["reason"] == "reviewed_source_match"
                 and row["member_sha256"] == pin)
        output.append(dict(predicate=name, locations=tuple(row["locations"]), member_sha256=pin))
    return tuple(output)


def _direct_findings(preview):
    """Allowlist the direct population separately from the fixed development rules."""
    metadata, rows = preview["direct_policy"], preview["declared_rows"]
    keys = {"version", "status", "evaluator_sha256", "binding_sha256", "population_sha256"}
    _require(type(rows) is list and len(rows) <= 48 and metadata["version"] == direct.VERSION
             and metadata["evaluator_sha256"] == preview["source_pins"]["nico/ordinary_direct_imports_v1.py"]
             and _hash(metadata["binding_sha256"])
             and metadata["population_sha256"] == _digest([row["rule"] for row in rows]))
    if metadata["status"] == "missing_declaration":
        _require(metadata.keys() == keys and not rows)
        return []
    _require(metadata["status"] == "authenticated" and _hash(metadata["policy_sha256"])
             and _hash(metadata["sites_sha256"]) and metadata.keys() == keys | {"policy", "policy_sha256", "sites_sha256"})
    findings = []
    for number, row in enumerate(rows, 2):
        rule, observation = row["rule"], row["observation"]
        _require(rule["policy"] == metadata["policy"] and rule["policy_sha256"] == metadata["policy_sha256"]
                 and rule["policy_lines"] == [number] and _hash(row["opportunity_id"]))
        locations = {k: _locations(observation[k]) for k in
                     ("lines", "dynamic_lines", "unresolved_lines", "uncertain_lines")}
        sites = observation["sites"]
        matched, unresolved = set(), set()
        for site in sites:
            _require(site.keys() == {"line", "column", "kind", "base", "target", "classification",
                                     "observations", "members_sha256"}
                     and site["kind"] in ("import", "from") and _hash(site["members_sha256"])
                     and site["classification"] in ("verified_internal", "verified_external", "unresolved")
                     and all(type(site[k]) is int and site[k] > 0 for k in ("line", "column", "observations")))
            if site["classification"] == "unresolved":
                unresolved.add(site["line"])
            if (site["classification"] == "verified_internal" and site["base"] == rule["base"]
                    and site["target"] == rule["target"]):
                matched.add(site["line"])
        _require(tuple(sorted(unresolved)) == locations["unresolved_lines"])
        reason, state = observation["reason"], observation["state"]
        source, target = row["source_sha256"], row["target_sha256"]
        if reason in ("confirmed_import", "verified_static_absence"):
            present = reason == "confirmed_import"
            _require(rule["applicability"] == "applies" and _hash(source) and _hash(target)
                     and locations["lines"] == tuple(sorted(matched)) and bool(matched) == present
                     and (present or not (locations["dynamic_lines"] or locations["uncertain_lines"])))
            conforms = present == (rule["obligation"] == "require")
            _require(state == ("verified_conformance" if conforms else "verified_violation"))
        elif reason == "declared_exclusion":
            _require(rule["applicability"] == "excluded" and rule["exceptions"] and _hash(source)
                     and state == "not_applicable" and not sites and not any(locations.values()))
        else:
            _require(state == "unknown" and not locations["lines"] and reason in (
                "direct_source_unverified", "direct_package_ambiguous", "direct_site_uncertain",
                "direct_dynamic", "direct_capture_incomplete"))
        # No answer, grant, raw run identifiers or authority keys enter a finding.
        # Preserve the internal marker even on a single extracted prediction.
        finding = dict(version=_DIRECT_FINDING, independent=False, split="excluded",
                       id=_digest([_DIRECT_FINDING, rule]), opportunity_id=row["opportunity_id"],
                       rule=rule, state=state, reason=reason, source_sha256=source, target_sha256=target,
                       observed_policy_sha256=metadata["policy_sha256"], sites=sites, **locations)
        digest = _digest([metadata, preview["run_binding_sha256"], preview["input_sha256"], finding])
        findings.append(dict(finding, evidence_sha256=digest, literal_present=None, package_sha256=None,
                             standalone=None, syntax_lines=(), literal_lines=(), import_lines=(),
                             direct_call_lines=(), corroborated_call_lines=()))
    return findings


_REQUIRED_SOURCES = {
    "scripts/ordinary_architecture_conformance_v1.py", "scripts/ordinary_continuity_source_v1.py",
    "nico/ordinary_architecture_boundary_v1.py", "scripts/ordinary_conformance_display_v1.py",
    "scripts/ordinary_conformance_screen_v1.py", "nico/ordinary_reviewer_callback_v1.py",
    "nico/ordinary_direct_policy_v1.py", "nico/ordinary_direct_imports_v1.py",
    "scripts/ordinary_continuity_review_v1.py", "scripts/ordinary_reviewer_enrollment_v1.py",
    "scripts/ordinary_reviewer_sessions_v1.py",
}


def _reviewed_sources(pins):
    from scripts import ordinary_reviewer_sessions_v1 as sessions

    release = sessions._RELEASE
    if (type(release) is not sessions.Release or sessions._INSTANCE is None
            or sessions._INSTANCE.release is not release):
        return False
    approved = release.conformance_sources
    return (type(pins) is dict and type(approved) is tuple
            and len(approved) == len(_REQUIRED_SOURCES)
            and all(type(row) is tuple and len(row) == 2 and type(row[0]) is str for row in approved)
            and dict(approved).keys() == _REQUIRED_SOURCES
            and all(_hash(digest) and pins.get(path) == digest for path, digest in approved))


def _private_display_pair(preview):
    """Allowlist once, before localization. No raw source, run, ledger or reviewer IDs."""
    _require(type(preview) is dict and preview["version"] == _PREVIEW
             and preview["scope"] == "nico_only_bounded_source_conformance"
             and preview["score_effect"] == preview["delivery_capacity_effect"] == "none"
             and preview["control_value"] is None
             and preview["unverified_scope"] == ["canonical_pipeline_continuity", "runtime_isolation"])
    _require(_reviewed_sources(preview["source_pins"]))
    rules = list(_fixed_rows())
    _require(preview["population_sha256"] == _digest(rules))
    scan, bootstrap = _rows(preview["groups"], 2)
    rows = _observations(scan, rules[:4]) + _observations(bootstrap, rules[4:])
    if any(row["standalone"] for row in rows):
        _require(all(row["standalone"] == rows[0]["standalone"] for row in rows))
    _require(_hash(preview["run_binding_sha256"]))
    rows.extend(_direct_findings(preview))
    _require(len({row["opportunity_id"] for row in rows}) == len({row["id"] for row in rows}) == len(rows))
    selected = [row["id"] for state in ("verified_violation", "unknown")
                for row in rows if row["state"] == state][:3]
    source = preview["source"]
    proof = {key: source[key] for key in ("repository", "commit_sha", "tree_sha", "receipt_sha256",
                                          "inventory_sha256", "observation_sha256", "unsupported")}
    _require(proof["repository"].isascii() and proof["repository"].lower() == "bonemantgrm/nico"
             and proof["tree_sha"] == preview["deployment_tree"]
             and all(re.fullmatch("[0-9a-f]{40}", proof[k]) for k in ("commit_sha", "tree_sha"))
             and all(_hash(proof[k]) for k in ("receipt_sha256", "inventory_sha256", "observation_sha256"))
             and type(proof["unsupported"]) is int and proof["unsupported"] >= 0)
    _require(_hash(source["study_inventory_sha256"]) and _hash(source["decisions_sha256"])
             and _hash(preview["input_sha256"])
             and preview["evaluator_sha256"] == preview["source_pins"]["nico/ordinary_architecture_boundary_v1.py"])
    # Bind predictions to the frozen inventory and exact input. Keep the
    # completed worksheet commitment outside the prediction digest so a
    # reviewer's decisions cannot change it. No raw identities cross here.
    record = dict(
        **proof, version=_DECISIONS, split="excluded", independent=False, score_effect="none",
        study_inventory_sha256=source["study_inventory_sha256"],
        run_binding_sha256=preview["run_binding_sha256"], direct_policy=preview["direct_policy"],
        input_sha256=preview["input_sha256"], evaluator_sha256=preview["evaluator_sha256"],
        population_sha256=preview["population_sha256"],
        findings=[dict(row, action=row["id"] in selected) for row in rows],
        prerequisites=_prerequisites(preview["compatibility_source_prerequisites"]),
    )
    evidence = _immutable({"case_sha256": _digest(source), "record": {**record, "digest": _digest(record)}})
    return {locale: {"version": _DISPLAY, "evidence": evidence} for locale in ("en-US", "es-MX")}
