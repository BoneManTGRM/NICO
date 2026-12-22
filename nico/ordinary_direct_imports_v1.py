"""Private static observations for authenticated direct Python import rules.

The caller authenticates declarations, reproduces the v4 inventory and sites
from Git, and rejoins the protected v2 targets before supplying source blobs.
This module neither reads the checkout nor executes the assessed source.
"""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
from hashlib import sha256

from nico import ordinary_architecture_boundary_v1 as boundary
from nico import ordinary_architecture_evaluator_v1 as evaluator
from nico import ordinary_architecture_receipt as projection


_MAX_SITES = 256
MAX_SOURCE_BYTES = 128 * 1024
_REGULAR = {"100644", "100755"}
_UNAVAILABLE = (AttributeError, KeyError, TypeError, ValueError, SyntaxError, OverflowError, RecursionError)


def _result(reason, state="unknown", *, sites=(), confirmed=(), uncertain=(), dynamic=()):
    return {
        "state": state, "reason": reason, "lines": sorted(set(confirmed)),
        "uncertain_lines": sorted(set(uncertain)), "dynamic_lines": sorted(dynamic),
        "unresolved_lines": sorted({s["line"] for s in sites if s["classification"] == "unresolved"}),
        "sites": list(sites),
    }


def _packages(path):
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _index(inventory, packages):
    # The authenticated inventory includes every tree. Its immediate
    # children therefore include even empty directories and opaque links.
    # Scan the entire population once, not once per declared path prefix.
    children = {p: [] for p in {".", *packages}}
    for path in inventory:
        parent = path.rpartition("/")[0] or "."
        if parent in children:
            children[parent].append(path)
    return {p: boundary._package_index(paths, [] if p == "." else [p])[p]
            for p, paths in children.items()}


def _module(path):
    if path.endswith("/__init__.py"):
        return path.removesuffix("/__init__.py").replace("/", ".")
    return path.removesuffix(".py").replace("/", ".")


def _root_matches(receipt):
    # The policy fixes the repository root for static internal names only.
    # A separate attestation must agree even when S has no import sites.
    facts = receipt["facts"]
    binding = facts["imports"]
    pin = binding["origin_sha256"]
    if pin is None:
        return True
    scope = projection._origin_scope(receipt["identity"], facts["members_sha256"],
                                     binding["inventory_sha256"])
    return scope is not None and scope[0] == pin and scope[1] == ["."]


def _explicit(path, index, inventory, python, binding):
    packages = _packages(path)
    if not packages or not path.endswith(".py") or not all(part.isidentifier() for part in path[:-3].split("/")):
        return False
    for package in packages:
        marker = package + "/__init__.py"
        if (marker not in python or inventory[marker][0] not in _REGULAR
                or inventory[package][0] != "040000"):
            return False
    return (projection._fold(packages[0]) not in binding["ambiguous"]
            and boundary._unique_target(index, path)
            and projection._python_import_base(path, _module(path), python) == path)


def _loader_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.value.id + "." + node.attr
    return None


def _aliases(names, assignments):
    found = set(names)
    pending = list(found)
    while pending:
        for alias in assignments.get(pending.pop(), ()):
            if alias not in found:
                found.add(alias)
                pending.append(alias)
    return found


def _dynamic_lines(tree, recorded):
    # As in the observer, names identify possible loading, never runtime
    # bindings. Follow simple assignments too. Do not inspect arguments or
    # infer a destination. Scope or rebinding uncertainty can only abstain.
    methods = {"importlib": "import_module", "builtins": "__import__"}
    loaders = {"__import__", "import_module"}
    assignments = defaultdict(set)
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in methods and alias.asname:
                    assignments[alias.name].add(alias.asname)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module in methods:
            for alias in node.names:
                if alias.name == methods[node.module]:
                    loaders.add(alias.asname or alias.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = _loader_name(node.value)
            if value:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                assignments[value].update(t.id for t in targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.Call):
            fn = node.func.target if isinstance(node.func, ast.NamedExpr) else node.func
            calls.append((node.lineno, _loader_name(fn)))
    # Resolve module aliases before following assignments of their methods.
    for module, method in methods.items():
        loaders.update(name + "." + method for name in _aliases({module}, assignments))
    loaders = _aliases(loaders, assignments)
    # Preserve repeated calls on a line without counting the same direct
    # witness in both the receipt and the source replay.
    detected = Counter(line for line, name in calls if name in loaders)
    return sorted((Counter(recorded) | detected).elements())


def _statements(raw, rows, recorded):
    # The shared reader checks encoding and matches the complete alias
    # multiset by (statement line, original base) against this source.
    _, _, tree = boundary._imports(raw, rows)
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            counts = Counter(alias.name for alias in node.names)
            members = []
        elif isinstance(node, ast.ImportFrom):
            members = [alias.name for alias in node.names]
            counts = {"." * node.level + (node.module or ""): len(members)}
        else:
            continue
        for base, count in counts.items():
            row = rows[node.lineno, base]
            # AST columns are UTF-8 byte offsets. Keep semicolon-separated
            # statements distinct even where the receipt combines them.
            sites.append({"line": node.lineno, "column": node.col_offset + 1,
                          "kind": "from" if members else "import", "base": base,
                          "target": row["target"], "classification": row["classification"],
                          "observations": count, "members": members})
    sites.sort(key=lambda s: (s["line"], s["column"], s["base"]))
    return sites, _dynamic_lines(tree, recorded)


def _alternative(site, source, wanted, target):
    """Possible spellings can prevent an absence claim, never prove a match."""
    if site["target"] == target:
        return True
    name = site["base"]
    suffix = name.lstrip(".")
    level = len(name) - len(suffix)
    if level:
        parts = source.split("/")
        if level >= len(parts):
            return True
        name = ".".join(parts[:-level] + ([suffix] if suffix else []))
    candidates = [wanted]
    members = site["members"]
    if site["classification"] == "unresolved":
        # Unproven short names may have a different search root or case.
        name = projection._fold(name)
        members = [projection._fold(m) for m in members]
        parts = projection._fold(wanted).split(".")
        candidates = [".".join(parts[i:]) for i in range(len(parts))]
    for candidate in candidates:
        if name == candidate or name.startswith(candidate + "."):
            return True
        # A parent from-import can select a member or a submodule. This
        # includes bare relative bases the projector cannot resolve.
        parent, _, child = candidate.rpartition(".")
        if name == parent and (child in members or "*" in members):
            return True
    return False


def _match(rule, statements, dynamic, unavailable):
    source, wanted, target = rule["source"], rule["base"], rule["target"]
    sites, confirmed, uncertain = [], [], []
    for site in statements:
        if (not unavailable and site["base"] == wanted and site["classification"] == "verified_internal"
                and site["target"] == target):
            confirmed.append(site["line"])
        elif _alternative(site, source, wanted, target):
            uncertain.append(site["line"])
        elif site["classification"] != "unresolved":
            continue
        # Retain a commitment to the original member list for replay,
        # without disclosing names outside the declaration.
        witness = site.copy()
        witness["members_sha256"] = projection._digest(witness.pop("members"))
        sites.append(witness)
    trace = dict(sites=sites, confirmed=confirmed, uncertain=uncertain, dynamic=dynamic)
    if unavailable:
        return _result(unavailable, **trace)
    if not confirmed:
        if uncertain:
            return _result("direct_site_uncertain", **trace)
        if dynamic:
            return _result("direct_dynamic", **trace)
    conforms = bool(confirmed) == (rule["obligation"] == "require")
    return _result("confirmed_import" if confirmed else "verified_static_absence",
                   "verified_conformance" if conforms else "verified_violation", **trace)


def observe(rules, evidence, inventory, bodies):
    """Retain each frozen obligation in order, including missing evidence."""
    try:
        modules, python, _ = evaluator._verified_input(evidence)
        receipt = evidence["receipt"]
        binding = receipt["facts"]["imports"]
        root_matches = _root_matches(receipt)
        sources = {rule["source"] for rule in rules}
        rows = {source: {} for source in sources}
        counts = Counter()
        for row in evidence["import_classifications"]:
            source = row["source"]
            if source in rows:
                counts[source] += row["observations"]
                if counts[source] <= _MAX_SITES:
                    rows[source][row["line"], row["base"]] = row
        packages = {package for rule in rules if rule["applicability"] == "applies"
                    for path in (rule["source"], rule["target"]) for package in _packages(path)}
        index = _index(inventory, packages)
    except _UNAVAILABLE:
        return [_result("direct_capture_incomplete") for _ in rules]

    parsed = {}

    def inspect(rule):
        source, target = rule["source"], rule["target"]
        if source not in python or not source.endswith(".py") or inventory[source][0] not in _REGULAR:
            return _result("direct_source_unverified")
        # Full Git replay already joined this regular member's hash to v2.
        # A signed scope exclusion needs no retained body or syntax analysis.
        if rule["applicability"] == "excluded" and rule["exceptions"] == ["explicit_scope_exclusion"]:
            return _result("declared_exclusion", "not_applicable")
        raw = bodies.get(source)
        if (type(raw) is not bytes or len(raw) > MAX_SOURCE_BYTES
                or sha256(raw).hexdigest() != modules[source]["sha256"]):
            return _result("direct_source_unverified")
        dynamic = binding["dynamic"].get(source, [])
        if (len(dynamic) > _MAX_SITES or counts[source] > _MAX_SITES
                or any(len(base) >= 256 for _, base in rows[source])):
            return _result("direct_capture_incomplete")
        if source not in parsed:
            parsed[source] = _statements(raw, rows[source], dynamic)
        statements, dynamic = parsed[source]
        if len(dynamic) > _MAX_SITES:
            return _result("direct_capture_incomplete")
        if rule["applicability"] == "excluded":
            if (rule["exceptions"] == ["single_file_no_layer_rule"]
                    and receipt["eligible"] == 1 and not receipt["unsupported"]
                    and not dynamic and not modules[source]["unresolved_imports"]
                    and {p for p, (mode, _) in inventory.items() if mode != "040000"} == {source}):
                return _result("declared_exclusion", "not_applicable")
            return _result("direct_capture_incomplete")
        unavailable = None
        if (rule["applicability"] != "applies" or rule["exceptions"] != []
                or rule["obligation"] not in ("require", "forbid") or source == target
                or target not in python or inventory[target][0] not in _REGULAR):
            unavailable = "direct_source_unverified"
        elif (not root_matches or rule["base"] != _module(target)
              or not all(_explicit(p, index, inventory, python, binding) for p in (source, target))):
            unavailable = "direct_package_ambiguous"
        return _match(rule, statements, dynamic, unavailable)

    result = []
    for rule in rules:
        try:
            result.append(inspect(rule))
        except _UNAVAILABLE:
            result.append(_result("direct_capture_incomplete"))
    return result
