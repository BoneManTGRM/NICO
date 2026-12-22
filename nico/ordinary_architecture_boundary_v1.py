"""Private development measurements for authored NICO source boundaries.

The caller authenticates the frozen v2 export and supplies an exact Git reader.
No application, policy installation, execution of assessed code or grade.
"""
from __future__ import annotations

import ast
from collections import Counter
from hashlib import sha256
import re
import warnings

from nico import ordinary_architecture_evaluator_v1 as evaluator
from nico import ordinary_architecture_receipt as projection
from nico.repository_snapshot import repository_snapshot_id

VERSION = "nico.ordinary-architecture-boundary.v1"
RULE = "nico.scan-service-cli-boundary.v1"
POLICY = "tests/test_local_governance_service.py"
POLICY_SHA256 = "c05d17684f9f420a78dae95047c232395348dbf5dd7a29406eb74fd8efabca4e"
SOURCE = "nico/local_scan_service.py"
# test_canonical_scan_service_has_no_legacy_cli_dependency, scan imports only.
# One opportunity per direction, including when no corresponding site exists.
_EDGES = (
    ("nico.cli", None, (165, 166)),
    ("nico.local_governance_service", "decide_action", (167,)),
    ("nico.local_store", "LocalStore", (168,)),
    ("nico.local_runtime_config", "DB_PATH", (169,)),
)


BOOTSTRAP_RULE = "nico.report-bootstrap-source.v1"
_BOOTSTRAP_POLICY = "tests/test_final_report_worker_bootstrap_and_diagnostics_v2.py"
_BOOTSTRAP_SHA256 = "7c8d2aee4ba4343195455844aaae22b306a159602680b226a876ec0ea12139dd"
_WEB = "nico/api/spanish_final_report_bootstrap.py"
_WORKER = "nico/api/final_report_worker_bootstrap.py"
_INSTALLERS = (
    ("comprehensive_final_report_process_isolation_v1", 88, 30),
    ("comprehensive_final_report_process_isolation_hardening_v2", 89, 31),
    ("comprehensive_production_proof_lifecycle_v1", 90, 32),
)


def _package_index(paths, packages):
    # Index each package separately. The receipt's ambiguity list covers
    # observed names under a trusted origin scope only. An absence claim
    # also needs the non-module inventory. Keep extension modules, opaque
    # links and directories, but don't mistake a sibling README for code.
    result = {}
    for parent in (".", *packages):
        names = projection._root_index([parent], paths) or {}
        result[parent] = {
            stem: {(root, name) for root, name in entries if "." not in name
                   or projection._fold(name).endswith((".py", ".pyc", ".pyo", ".pyd", ".so", ".pyw"))}
            for stem, entries in names.items()
        }
    return result


def _unique_target(index, target):
    parent = "."
    *folders, filename = target.split("/")
    for folder in folders:
        if index[parent].get(projection._fold(folder)) != {(parent, folder)}:
            return False
        parent = folder if parent == "." else parent + "/" + folder
        if index[parent].get("__init__") != {(parent, "__init__.py")}:
            return False
    return index[parent].get(projection._fold(filename[:-3])) == {(parent, filename)}


def opportunities(rule=RULE):
    if rule == BOOTSTRAP_RULE:
        policy = {"rule": rule, "policy": _BOOTSTRAP_POLICY, "policy_sha256": _BOOTSTRAP_SHA256}
        for module, parent_line, child_line in _INSTALLERS:
            installer = {**policy, "base": "nico." + module, "target": "nico/" + module + ".py",
                         "marker": "install_" + module}
            yield {**installer, "source": _WEB, "policy_lines": [parent_line], "obligation": "require"}
            yield {**installer, "source": _WORKER, "policy_lines": [child_line], "obligation": "forbid"}
        # This is a source-text exclusion. It does not resolve the child
        # through the implicit nico.api namespace or select a runtime target.
        yield {**policy, "source": _WEB, "policy_lines": [92], "obligation": "forbid",
               "marker": "final_report_worker_bootstrap", "target": _WORKER, "base": None}
        return
    if rule != RULE:
        raise ValueError("unknown_boundary_rule")
    for base, member, lines in _EDGES:
        yield {"rule": RULE, "policy": POLICY, "policy_sha256": POLICY_SHA256, "policy_lines": list(lines),
               "source": SOURCE, "target": base.replace(".", "/") + ".py", "base": base,
               "required_member": member, "obligation": "require" if member else "forbid"}


def _imports(raw, rows):
    # The receipt retains bases and counts, but drops the import form and members.
    # Membership and the blob hash have already been checked. An empty blob
    # is a complete zero-site observation, unlike a missing source.
    if b"\0" in raw or any(re.match(rb"^[ \t\f]*#.*?coding[:=]", line)
                           for line in raw.splitlines()[:2]):
        raise ValueError("unsupported_source_encoding")
    text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(text)
    lines = text.encode().split(b"\n")
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            # A from-import shares its base across aliases. Only the first
            # imported name can supply the literal for a specific member.
            head = lines[node.lineno - 1][node.col_offset:node.col_offset + 96]
            for alias in node.names:
                base, member = alias.name, None
                if isinstance(node, ast.ImportFrom):
                    base, member = "." * node.level + (node.module or ""), alias.name
                prefix = head if alias.name == node.names[0].name else (
                    head.split(b" import ", 1)[0] if member is not None else b"")
                imports.append((node.lineno, base, member, prefix))
    if Counter((n, base) for n, base, _, _ in imports) != Counter(
            {site: row["observations"] for site, row in rows.items()}):
        raise ValueError("source_site_mismatch")
    return text, imports, tree


def _judge(edge, text, imports, rows, dynamic):
    base, target, member = edge["base"], edge["target"], edge["required_member"]
    literals = (f"from {base} import {member}",) if member else (f"from {base}", f"import {base}")
    prefixes = tuple(item.encode() for item in literals)
    leaf = base.split(".")[-1]
    literal_lines = [n for n, value in enumerate(text.split("\n"), 1)
                     if any(marker in value for marker in literals)]
    literal = bool(literal_lines)
    syntax = []
    witnesses = []
    uncertain = set()
    for line, name, symbol, statement in imports:
        site = rows[line, name]
        if name == base and (member is None or member == symbol):
            syntax.append(line)
            # Require corroboration on this statement. A decoy comment or
            # longer module prefix elsewhere cannot supply the literal.
            if (site["classification"] != "verified_internal" or site["target"] != target
                    or not statement.startswith(prefixes)):
                uncertain.add(line)
            else:
                witnesses.append(line)
        elif ((site["target"] == target and (name != base or symbol in (None, "*")))
              or (name.strip(".") in ("", "nico") and symbol in (leaf, "*"))
              or (name.lstrip(".") in (leaf, base) and name != base)
              or name.startswith(base + ".")):
            uncertain.add(line)
    # A verified directed prohibition needs no return path. A different
    # uncertain site cannot undo a corroborated breach. An AST-only match
    # without the authored literal stays unresolved under this v1 rule.
    if not member and witnesses:
        status, reason = "violation", "confirmed_import"
    elif uncertain or literal != bool(witnesses):
        status, reason = "unresolved", "ambiguous_form_or_literal_disagreement"
    elif dynamic:
        status, reason = "unresolved", "dynamic_import_uncertainty"
    else:
        status = "pass" if bool(witnesses) == bool(member) else "violation"
        reason = "confirmed_import" if witnesses else "verified_static_absence"
    return {**edge, "status": status, "reason": reason, "lines": sorted(witnesses),
            "uncertain_lines": sorted(uncertain),
            "literal_present": literal, "literal_lines": literal_lines, "syntax_lines": sorted(syntax)}


def _competing_bindings(statement, name):
    """Locate possible module writes without counting function-local stores."""
    pending = [statement]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            if getattr(node, "name", None) == name:
                yield node.lineno
            # Headers are in the enclosing scope. Keep explicit global
            # declarations uncertain without reasoning about invocation.
            pending.extend(child for field, value in ast.iter_fields(node) if field != "body"
                           for child in (value if isinstance(value, list) else [value])
                           if isinstance(child, ast.AST))
            for child in ast.walk(node):
                if isinstance(child, ast.Global) and name in child.names:
                    yield child.lineno
            continue
        if isinstance(node, ast.comprehension):
            pending.extend([node.iter, *node.ifs])  # The iteration target is local.
            continue
        if isinstance(node, ast.AnnAssign) and node.value is None and isinstance(node.target, ast.Name):
            pending.append(node.annotation)  # An annotation alone does not replace the binding.
            continue
        pending.extend(ast.iter_child_nodes(node))
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, (ast.Store, ast.Del)):
            yield node.lineno
        elif isinstance(node, ast.alias):
            if node.name == "*" or (node.asname or node.name.split(".")[0]) == name:
                yield node.lineno
        elif getattr(node, "name", None) == name or getattr(node, "rest", None) == name:
            yield node.lineno


def _bootstrap_observation(edge, text, tree, rows, dynamic):
    """Corroborate the policy's literal checks without attributing runtime ownership."""
    name, base = edge["marker"], edge["base"]
    locations = [n for n, line in enumerate(text.split("\n"), 1) if name in line]
    imports, calls, corroborated = [], [], []
    uncertain = set()
    bound = False
    for node in tree.body:
        if (base and isinstance(node, ast.ImportFrom) and not node.level and node.module == base
                and [a.name for a in node.names if (a.asname or a.name) == name] == [name]):
            site = rows[node.lineno, base]
            if site["classification"] == "verified_internal" and site["target"] == edge["target"]:
                imports.append(node.lineno)
                bound = True
                continue
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Expr)):
            call = node.value
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == name:
                calls.append(call.lineno)
                if bound:
                    corroborated.append(call.lineno)
        if bound:
            conflicts = set(_competing_bindings(node, name))
            if conflicts:
                uncertain.update(conflicts)
                bound = False

    required = edge["obligation"] == "require"
    # An import, comment or string alone does not witness a direct call.
    # Conversely, a forbidden literal is a breach of the authored text
    # check even when it occurs only in a comment. Never call it execution.
    if not required and locations:
        status, reason = "violation", "forbidden_source_literal"
    elif not locations:
        uncertain.update(n.lineno for n in ast.walk(tree)
                         if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names))
        if dynamic or uncertain:
            status, reason = "unresolved", "indirect_import_uncertainty"
        else:
            status, reason = ("violation" if required else "pass"), "verified_literal_absence"
    elif dynamic:
        status, reason = "unresolved", "indirect_import_uncertainty"
    elif corroborated:
        status, reason = "pass", "static_import_and_call_syntax"
    else:
        status, reason = "unresolved", "installer_syntax_unconfirmed"
    return {**edge, "status": status, "reason": reason, "lines": locations,
            "uncertain_lines": sorted(uncertain) if status == "unresolved" else [],
            "literal_present": bool(locations), "literal_lines": locations,
            "import_lines": imports, "direct_call_lines": calls,
            "corroborated_call_lines": corroborated}


def review(case, read_snapshot, *, rule=RULE):
    """Reconcile a development case without reducing its frozen denominator."""
    evidence = case["evidence"]
    edges = list(opportunities(rule))
    sources = {edge["source"] for edge in edges}
    result = {"version": VERSION, "rule": rule, "case_id": case["case_id"], "score_effect": "none",
              "case_sha256": projection._digest(case), "identity": None, "out_of_scope": None}

    def finish(status=None, reason=None, measurements=None):
        rows = measurements if measurements is not None else [
            {**edge, "status": status, "reason": reason, "lines": None, "literal_present": None}
            for edge in edges]
        counts = Counter(row["status"] for row in rows)
        return {**result, "opportunities": rows, "counts": {key: counts[key] for key in
                ("pass", "violation", "unresolved", "out_of_scope")}}

    if evidence is None:
        return finish("unresolved", "projection_unavailable")
    try:
        result["input_sha256"] = projection._digest(evidence)
        receipt = evidence["receipt"]
        identity, facts = receipt["identity"], receipt["facts"]
        modules, python, _ = evaluator._verified_input(evidence)
        result.update(identity={k: identity[k] for k in
                                ("run_id", "repository", "commit_sha", "tree_sha", "snapshot_id")},
                      receipt_sha256=receipt["digest"],
                      observation_sha256=facts["observation_sha256"],
                      inventory_sha256=facts["imports"]["inventory_sha256"],
                      out_of_scope={"other_python_modules": len(python - sources),
                                    "non_python_modules": len(modules) - len(python),
                                    "unsupported_entries": receipt["unsupported"]})
        if not identity["repository"].isascii() or identity["repository"].lower() != "bonemantgrm/nico":
            return finish("out_of_scope", "other_repository")
        if (identity["snapshot_id"] != repository_snapshot_id(identity["run_id"], identity["repository"])
                or not modules.keys() <= set(case["module_paths"])):
            return finish("unresolved", "snapshot_or_population_mismatch")
        # Only a complete Git inventory with exactly one regular Python
        # member can exclude all inter-file obligations on this basis.
        if len(python) == len(modules) == receipt["eligible"] == 1 and not receipt["unsupported"]:
            bodies, outside = read_snapshot(evidence, python)
            path, = python
            # Applicability belongs to the whole profile. A lone endpoint
            # or declaration leaves the rest of its evidence missing.
            declared = {item[key] for profile in (RULE, BOOTSTRAP_RULE)
                        for item in opportunities(profile) for key in ("source", "target", "policy")}
            if (not outside and set(case["module_paths"]) == python and bodies.keys() == python
                    and sha256(bodies[path]).hexdigest() == modules[path]["sha256"]
                    and not facts["imports"]["dynamic"] and not modules[path]["unresolved_imports"]
                    and path not in declared and path != "nico/__init__.py"):
                result["member_sha256"] = {path: modules[path]["sha256"]}
                return finish("out_of_scope", "single_file_no_layer_rule")

        policy = edges[0]["policy"]
        paths = {policy, *sources, "nico/__init__.py", *(edge["target"] for edge in edges)} & python
        # Verify available members before distinguishing a missing declaration
        # from a failed replay. One missing endpoint cannot mask another edge.
        bodies, outside_modules = read_snapshot(evidence, paths)
        if not (set(case["module_paths"]) - modules.keys()) <= outside_modules:
            return finish("unresolved", "snapshot_or_population_mismatch")
        if bodies.keys() != paths or any(sha256(bodies[p]).hexdigest() != modules[p]["sha256"] for p in paths):
            return finish("unresolved", "git_member_mismatch")
        members = result["member_sha256"] = {p: modules[p]["sha256"] for p in sorted(paths)}
        if members.get(policy) != edges[0]["policy_sha256"]:
            return finish("unresolved", "rule_or_endpoint_unverified")
        package_index = _package_index(modules.keys() | outside_modules, ["nico"])
        parsed = {}
        for source in sorted(sources & paths):
            rows = {(r["line"], r["base"]): r for r in evidence["import_classifications"] if r["source"] == source}
            text, imports, tree = _imports(bodies[source], rows)
            dynamic = facts["imports"]["dynamic"].get(source, [])
            summary = {"dynamic_lines": dynamic, "unresolved_imports": modules[source]["unresolved_imports"],
                       "import_observations": len(imports)}
            if rule == RULE:
                result.update(summary)
            else:
                result.setdefault("sources", {})[source] = summary
            parsed[source] = (text, imports, tree, rows, dynamic)

        def observe(edge):
            source, base = edge["source"], edge["base"]
            # The worker exclusions and child marker are literal checks
            # on this source. They require no resolution of a target.
            if source in parsed and rule == BOOTSTRAP_RULE and edge["obligation"] == "forbid":
                text, _, tree, rows, dynamic = parsed[source]
                return _bootstrap_observation(edge, text, tree, rows, dynamic)
            if not {source, edge["target"], "nico/__init__.py"} <= paths:
                reason = "rule_or_endpoint_unverified"
            elif base and (not _unique_target(package_index, edge["target"])
                           or "nico" in facts["imports"]["ambiguous"]
                           or projection._python_import_base(source, base, python) != edge["target"]):
                reason = "package_ambiguous"
            else:
                text, imports, tree, rows, dynamic = parsed[source]
                if rule == RULE:
                    return _judge(edge, text, imports, rows, dynamic)
                return _bootstrap_observation(edge, text, tree, rows, dynamic)
            return {**edge, "status": "unresolved", "reason": reason, "lines": None, "literal_present": None}

        return finish(measurements=[observe(edge) for edge in edges])
    except (AttributeError, KeyError, TypeError, ValueError, OSError, SyntaxError, OverflowError, RecursionError):
        return finish("unresolved", "protected_input_or_git_replay_failed")
