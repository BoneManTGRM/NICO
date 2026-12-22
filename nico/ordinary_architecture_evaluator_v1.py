"""Provisional static Architecture measurement. No release registration or I/O.

Only the protected projector establishes origin. An offline trace rechecks
consistency, but cannot authenticate a submitted graph or grant score credit.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from fractions import Fraction
from hashlib import sha256
import json
import re

from nico import ordinary_architecture_receipt as projection

VERSION = "nico.ordinary-architecture-evaluator.v1"
INPUT = "nico.architecture-evaluator-input.v2"
RECEIPT = "nico.ordinary-architecture-receipt.v4"
IMPORTS = "nico.architecture-import-classification.v1"
MODULES = "module_markers"
IMPORT_REVIEW = "python_import_classification"
LINKS = "python_import_base_cycles"
INFRASTRUCTURE = "declared_infrastructure"


def criteria() -> dict:
    """Machine-readable proposal. No acceptance bounds or human decisions."""
    return {
        "measurement": VERSION,
        MODULES: {"unit": "observed module", "measure": "same-directory marker", "scored": False},
        IMPORT_REVIEW: {"unit": "source and site", "measure": IMPORTS, "scored": False},
        LINKS: {
            "unit": "distinct directed Python import-base pair between different modules",
            "measure": "percentage of pairs outside multi-module strongly connected components",
            "weight": "one per pair, regardless of site or alias count",
            "rounding": "nearest_integer_ties_to_even",
            "abstain": "invalid or incomplete evidence, no pairs, or any indeterminate return path",
            "indeterminate": "no observed return and target can reach an unresolved, dynamic or self site",
            "imports": IMPORTS,
            "external": "only a site with protected origin and shadow clearance is excluded",
            "scope": "static matched Python import bases only",
            "scored": True,
        },
        INFRASTRUCTURE: {"unit": "snapshot", "measure": "verified declaration count", "scored": False},
    }


class _Abstain(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise _Abstain(reason)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _member(path, digest, group):
    _require(isinstance(path, str) and projection._path(path)
             and projection._group(path, {"mode": "100644"}) == group
             and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
             and digest.strip("0"), "invalid_member")


def _verified_input(evidence):
    _require(isinstance(evidence, dict) and evidence.get("version") == INPUT, "input_unavailable_or_wrong_version")
    _require(set(evidence) == {"version", "receipt", "source_modules", "package_manifests",
                               "python_import_base_matches", "import_classifications",
                               "runtime_verified", "ownership_verified"}
             and evidence["runtime_verified"] is False and evidence["ownership_verified"] is False,
             "outside_static_scope")
    receipt = evidence["receipt"]
    _require(isinstance(receipt, dict) and receipt.get("version") == RECEIPT, "wrong_receipt_version")
    _require(projection.valid_receipt(receipt, receipt["identity"]), "invalid_receipt")
    _require(receipt["status"] == "verified" and receipt["missing"] == 0, "incomplete_inventory")
    facts = receipt["facts"]
    modules, manifests = evidence["source_modules"], evidence["package_manifests"]
    _require(isinstance(modules, dict) and isinstance(manifests, dict) and modules
             and len(modules) == facts["components"] and len(manifests) == facts["dependency_declarations"]
             and modules.keys().isdisjoint(manifests), "module_population_mismatch")
    _require(not (facts["qt_xml_excluded"] and projection.QT_REFERENCE in modules),
             "excluded_fixture_in_graph")
    members = dict(manifests)
    for path, digest in manifests.items():
        _member(path, digest, "dependency_declarations")
    python = set()
    for path, row in modules.items():
        _require(isinstance(row, dict) and set(row) == {"language", "sha256", "same_directory_marker",
                                                        "unresolved_imports"}, "invalid_module")
        _member(path, row["sha256"], "components")
        members[path] = row["sha256"]
        is_python = path.lower().endswith(".py")
        if is_python:
            python.add(path)
        _require(row["language"] == ("python" if is_python else "javascript-typescript")
                 and type(row["unresolved_imports"]) is int and row["unresolved_imports"] >= 0,
                 "module_metadata_mismatch")
        directory, separator, _ = path.rpartition("/")
        marker = directory + separator + ("__init__.py" if is_python else "package.json")
        _require(row["same_directory_marker"] == (marker if marker in modules or marker in manifests else None),
                 "marker_mismatch")
    _require(_digest(members) == facts["members_sha256"], "member_commitment_mismatch")

    # Never subtract a reported external total. Rebuild the classification
    # from the committed raw sites and the independently pinned scope.
    rows = evidence["import_classifications"]
    _require(isinstance(rows, list) and facts["imports"]["version"] == IMPORTS, "missing_import_sites")
    raw = []
    for row in rows:
        path, line, name, count = (row[k] for k in ("source", "line", "base", "observations"))
        _require(path in modules and type(line) is int and line > 0 and type(count) is int and count > 0
                 and isinstance(name, str) and (bool(name) if path in python else name == ""),
                 "invalid_import_site")
        _require(not raw or raw[-1][:3] < [path, line, name], "duplicate_or_unordered_import_site")
        raw.append([path, line, name, count])
    expected_rows, expected_edges, unknown = projection._import_projection(
        receipt["identity"], facts, python, raw)
    _require(rows == expected_rows and all(row["unresolved_imports"] == unknown[path]
                 for path, row in modules.items()), "import_classification_mismatch")
    external = sum(row["observations"] for row in rows if row["classification"] == "verified_external")
    matches = evidence["python_import_base_matches"]
    _require(isinstance(matches, list), "missing_relationships")
    sites = defaultdict(dict)
    for item in matches:
        _require(isinstance(item, dict) and set(item) == {"source", "target", "line", "observations"},
                 "invalid_relationship")
        source, target = item["source"], item["target"]
        line, count = item["line"], item["observations"]
        _require(source in python and target in python and type(line) is int and line > 0
                 and type(count) is int and count > 0, "invalid_relationship_endpoint_or_site")
        locations = sites[source, target]
        _require(line not in locations, "duplicate_relationship_site")
        locations[line] = count
        # A bare file may sit directly in an authenticated import root.
        # Otherwise the immediate package must be explicit and unshadowed.
        parent = target.rpartition("/")[0]
        base = target.removesuffix("/__init__.py") if target.endswith("/__init__.py") else target[:-3]
        package = parent and parent + "/__init__.py" in python and parent + ".py" not in python
        _require(target.endswith(".py") and (package or facts["imports"]["origin_sha256"] is not None)
                 and target.rsplit("/", 1)[-1][:-3].isidentifier()
                 and not ({base + ".py", base + "/__init__.py"} <= python),
                 "ambiguous_import_base")
    matched = sum(sum(lines.values()) for lines in sites.values())
    unresolved = sum(row["unresolved_imports"] for row in modules.values())
    _require(matched + external + unresolved == facts["interactions"]["import"]
             and {(s, t, line): n for (s, t), lines in sites.items() for line, n in lines.items()}
             == expected_edges, "import_population_mismatch")

    # Supplemental rows retain exact structural sites. Cross-check those
    # independently. Primary sites are bound by the protected rejoin upstream.
    supplemental = facts["supplement"]
    dynamic = facts["imports"]["dynamic"]
    _require(dynamic.keys() <= python, "dynamic_import_source_mismatch")
    actual = {(path, line, name): count for path, line, name, count in raw if path in supplemental}
    expected = Counter()
    infrastructure = 0
    for path, row in supplemental.items():
        if path not in members:
            _require(projection._group(path, {"mode": "100644"}) == "declared_infrastructure",
                     "supplement_membership_mismatch")
            infrastructure += 1
            continue
        _require(row["sha256"] == members[path], "supplement_digest_mismatch")
        _require(dynamic.get(path) == row.get("dynamic_import_lines"), "dynamic_import_site_mismatch")
        for kind, line, name in row["sites"]:
            if kind == "import":
                expected[path, line, name] += 1
    _require(infrastructure <= facts[INFRASTRUCTURE] and actual == expected, "supplement_site_mismatch")
    return modules, python, sites


def _components(graph, reverse):
    """Iterative Kosaraju traversal. Deep import chains must not exhaust the call stack."""
    visited, finish = set(), []
    for root in sorted(graph):
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(graph[root]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                finish.append(node)
                stack.pop()
            elif child not in visited:
                visited.add(child)
                stack.append((child, iter(graph[child])))
    component = {}
    groups = []
    for root in reversed(finish):
        if root in component:
            continue
        pending = [root]
        group = []
        component[root] = root
        while pending:
            node = pending.pop()
            group.append(node)
            for parent in reverse[node]:
                if parent not in component:
                    component[parent] = root
                    pending.append(parent)
        if len(group) > 1:
            groups.append(sorted(group))
    return component, sorted(groups)


def _relationships(modules, python, sites, dynamic, *, trace=True):
    graph = {path: [] for path in sorted(python)}
    reverse = {path: [] for path in graph}
    for source, target in sorted(sites):
        if source != target:
            graph[source].append(target)
            reverse[target].append(source)
    component, groups = _components(graph, reverse)

    # Only verified external sites have been removed from the unknowns.
    # A reachable unknown or self base can hide a return route, but cannot
    # erase a cycle for which we already have witnesses.
    uncertain = {path: path for path in graph
                 if modules[path]["unresolved_imports"] or path in dynamic or (path, path) in sites}
    pending = deque(uncertain)
    while pending:
        node = pending.popleft()
        for parent in reverse[node]:
            if parent not in uncertain:
                uncertain[parent] = uncertain[node]
                pending.append(parent)

    pairs = []
    results = Counter()
    for (source, target), lines in sorted(sites.items()):
        if source == target:
            result = "self_base_ambiguous"
        elif component[source] == component[target]:
            result = "observed_cycle"
        elif target in uncertain:
            result = "indeterminate_return_path"
        else:
            result = "no_observed_return_path"
        results[result] += 1
        if trace:
            pairs.append({"source": source, "target": target, "result": result,
                          "uncertain_at": uncertain[target] if result == "indeterminate_return_path" else None,
                          "sites": [{"line": line, "observations": lines[line]} for line in sorted(lines)]})

    total = sum(results.values()) - results["self_base_ambiguous"]
    outside = results["no_observed_return_path"]
    reason = None
    if not python:
        reason = "no_python_modules"
    elif not total:
        reason = "no_supported_inter_module_pairs"
    elif results["indeterminate_return_path"]:
        reason = "indeterminate_return_path"
    return {"pairs": pairs, "cyclic_components": groups, "counts": dict(sorted(results.items())),
            "numerator": outside, "denominator": total, "abstention_reason": reason,
            "score": None if reason else round(Fraction(100 * outside, total))}


def _import_limitation(path, row, python, sites, outgoing, dynamic):
    if path not in python:
        return "language_outside_python_graph"
    if path in dynamic:
        return "dynamic_import_unresolved"
    if row["unresolved_imports"]:
        return "unresolved_import_base"
    if (path, path) in sites:
        return "self_base_ambiguous"
    if path not in outgoing:
        return "no_observed_pairs"
    return None


def review(evidence: dict | None) -> dict:
    """Private, reproducible trace. Never retain this trace in an assessment or PDF."""
    try:
        modules, python, sites = _verified_input(evidence)
    except _Abstain as exc:
        reason = str(exc)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        reason = "malformed_evidence"
    else:
        receipt = evidence["receipt"]
        facts = receipt["facts"]
        links = _relationships(modules, python, sites, facts["imports"]["dynamic"])
        imports = evidence["import_classifications"]
        import_review = {"binding": facts["imports"], "sites": imports,
                         "counts": {kind: sum(row["observations"] for row in imports
                                              if row["classification"] == kind)
                                    for kind in ("verified_internal", "verified_external", "unresolved")}}
        outgoing = {source for source, target in sites if source != target}
        markers = []
        for path, row in sorted(modules.items()):
            marker = row["same_directory_marker"]
            markers.append({"path": path, "sha256": row["sha256"], "marker": marker,
                            "marker_sha256": (modules[marker]["sha256"] if marker in modules
                                              else evidence["package_manifests"].get(marker)),
                            "language": row["language"], "unresolved_imports": row["unresolved_imports"],
                            "marker_limitation": None if marker else "no_same_directory_marker",
                            "import_limitation": _import_limitation(path, row, python, sites, outgoing,
                                                                     facts["imports"]["dynamic"])})
        declarations = {path: row["sha256"] for path, row in sorted(facts["supplement"].items())
                        if path not in modules and path not in evidence["package_manifests"]}
        infrastructure = {"count": facts[INFRASTRUCTURE], "scope_sha256": facts["scope_sha256"],
                          "supplement_sha256_by_path": declarations,
                          "limitation": ("declarations_only" if facts[INFRASTRUCTURE]
                                         else "no_declarations_observed")}
        return {"version": VERSION, "input_sha256": _digest(evidence),
                "receipt_sha256": receipt["digest"], "scope_sha256": facts["scope_sha256"],
                "unsupported": receipt["unsupported"], "score": links["score"],
                "abstention_reason": links["abstention_reason"],
                "criteria": {MODULES: {"modules": markers, "manifest_count": len(evidence["package_manifests"])},
                             IMPORT_REVIEW: import_review, LINKS: links, INFRASTRUCTURE: infrastructure}}
    return {"version": VERSION, "score": None, "abstention_reason": reason,
            "criteria": {key: {"abstention_reason": reason}
                         for key in (MODULES, IMPORT_REVIEW, LINKS, INFRASTRUCTURE)}}


def evaluate(evidence: dict) -> int | None:
    """Native candidate entry point. Only a separately approved release may use its result."""
    # Keep review-only per-pair/site traces and module markers out of scoring.
    try:
        modules, python, sites = _verified_input(evidence)
    except (_Abstain, AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None
    dynamic = evidence["receipt"]["facts"]["imports"]["dynamic"]
    return _relationships(modules, python, sites, dynamic, trace=False)["score"]
