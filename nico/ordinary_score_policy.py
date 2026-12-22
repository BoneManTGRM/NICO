"""Restore NICO's distinct-pair cycle measure and declared-python.v2 checks.

Only exact, statically resolved module dependencies within the measured source
population count. No claims about runtime behavior, external or dynamic links.
"""
import ast
from fractions import Fraction
import posixpath

from nico import declared_python_countercheck_v1 as lexical
from nico.source_acquisition_truth import _digest


def require(value):
    if not value:
        raise ValueError("unverified_architecture_population")


def _python_edges(path, tree, modules):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                yield modules.get(item.name)
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = path.split("/")
                if node.level >= len(parts):
                    yield None
                    continue
                base = ".".join(parts[:-node.level] + ([base] if base else []))
            if base in modules:
                yield modules[base]
            elif not all(base + "." + item.name in modules for item in node.names):
                yield None
            for alias in node.names:
                member = base + "." + alias.name
                if member in modules:
                    yield modules[member]


def _web_edges(path, row, files):
    require(row["method"] == "typescript_compiler_ast" and row["parser_diagnostic_count"] == 0)
    targets = set()
    for name in row["imports"]:
        if not name.startswith("."):
            yield None
            continue
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
        variants = {base} | {base + stem + ext for stem in ("", "/index")
                             for ext in (".ts", ".tsx", ".js", ".jsx")}
        target, = variants & files.keys()
        targets.add(target)
    require(sorted(targets) == row["internal_imports"])
    yield from targets


def collect(files, analyses):
    """Use complete parser rows before hotspot and graph display truncation."""
    from nico.ordinary_architecture_evaluator_v1 import _relationships
    from nico.ordinary_direct_imports_v1 import _dynamic_lines
    rows = {row["path"]: row for row in analyses}
    require(len(rows) == len(analyses) and rows.keys() == files.keys())
    modules = {}
    for path in files:
        if path.endswith(".py"):
            name = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            require(name not in modules)
            modules[name] = path
    # Neither parser supplies authenticated site origin and shadow clearance.
    # Keep each unmatched site unresolved, even for familiar package names.
    population = {path: {"unresolved_imports": 0} for path in files}
    pairs = {}
    dynamic = set()
    for path, row in rows.items():
        require(row["status"] == "analyzed")
        if path.endswith(".py"):
            raw = files[path].encode("utf-8")
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(lexical._decode(raw))
            if _dynamic_lines(tree, []):
                dynamic.add(path)
            targets = _python_edges(path, tree, modules)
        else:
            targets = _web_edges(path, row, files)
        for target in targets:
            if target is None:
                population[path]["unresolved_imports"] += 1
            else:
                pairs[path, target] = ()
    links = _relationships(population, population, pairs, dynamic, trace=False)
    return dict(unresolved_imports=sum(m["unresolved_imports"] for m in population.values()),
                abstention_reason=links["abstention_reason"],
                nodes=len(files), edges=links["denominator"], outside_cycles=links["numerator"],
                pairs_sha256=_digest(sorted(pairs)), dynamic_modules=len(dynamic))


VERSION = "nico.ordinary-static-architecture.v1"
CAPACITY = "nico.immutable-delivery-capacity.v2"
KEY = "ordinary_static_architecture_v1"
SECTIONS = {"code_audit", "dependency_health", "secrets_review", "static_analysis",
            "ci_cd", "architecture_debt", "velocity_complexity"}
_INVALID = (ImportError, IndexError, KeyError, AttributeError, ValueError, TypeError, SyntaxError, RecursionError, OverflowError)


def observe(files, analyses):
    """No content retention. Bind the full eligible inputs, not the displayed hotspots."""
    from nico.snapshot_execution_inputs import raw_input_record
    try:
        # Never substitute a Python metric for a native build.
        scoped = {p: text for p, text in files.items() if p.endswith((".py", ".js", ".jsx", ".ts", ".tsx"))}
        rows = [item for item in analyses if item["path"] in scoped]
        result = collect(scoped, rows)
        return dict(result, version=VERSION, inputs_sha256=_digest({
            p: raw_input_record(text.encode("utf-8")) for p, text in scoped.items()
        }))
    except _INVALID:
        return None


def _declaration(repo, profile, inventory, manifest, context):
    """Apply the saved two-reader version only to the original NICO policy boundary."""
    from nico import declared_python_readers_v2 as readers
    measure = readers.measure
    rules = readers.rules()
    entries = {p: (item["mode"], item["sha"]) for p, item in inventory.items()}
    # The collector verified the root. A flat listing proves the directory
    # through its descendants, without inventing a directory object ID.
    require(any(p.startswith("nico/") for p in entries))
    entries.setdefault("nico", ("040000", None))
    require(entries[readers.WITNESS] == ("100644", measure.scope._WITNESS_BLOB))
    projection = measure.direct.projection
    receipt = projection.build_receipt(
        _workflow_identity(repo), profile, repo["architecture_evidence"]["source_observation"])
    evidence = projection.evaluation_input(receipt, repo, context)
    require(evidence)
    _, python, _ = measure.direct.evaluator._verified_input(evidence)
    paths = {readers.SOURCE, "nico/__init__.py", *(r["target"] for r in rules)}
    require(paths <= manifest["members"].keys() and paths <= python)
    raw = profile["files"][readers.SOURCE].encode("utf-8")
    observed = measure.observe(raw, manifest["members"][readers.SOURCE]["sha256"], rules, python,
                               protected=(evidence, entries))
    observed["architecture_receipt_sha256"] = _digest(receipt)
    repo["ordinary_architecture_receipt"] = receipt
    require(observed["applicable"] == observed["verified"] == len(rules))
    return observed


def _workflow_identity(repo):
    return {**{k: repo[k] for k in ("run_id", "repository", "customer_id", "project_id", "snapshot_id")},
            "tree_sha": repo["snapshot_tree_sha"], "commit_sha": repo["snapshot_commit_sha"]}


def bind_workflows(repo, profile, workflows, context):
    """Derive controls from complete Git blobs, never from workflow comments or run status."""
    try:
        manifest = repo["execution_input_manifest"]
        inventory = profile["raw_blob_inventory"]
        require(repo["required_source_evidence_complete"] is True)
        if repo["repository"].casefold() == "bonemantgrm/nico":
            repo["ordinary_declaration"] = _declaration(repo, profile, inventory, manifest, context)
        from nico import ordinary_workflow_receipt as ci
        identity = _workflow_identity(repo)
        entries = [dict(item, path=p) for p, item in inventory.items()]
        blobs = {p: text.encode("utf-8") for p, text in workflows.items()}
        proof = ci.build_receipt(identity, entries, manifest["inventory_complete"], blobs)
        require(ci.valid_receipt(proof, identity) and proof["status"] == "verified")
        require(sorted(workflows) == sorted(p for p in inventory if ci.workflow_path(p)))
        repo["ordinary_workflow_binding"] = proof
    except _INVALID:
        return


def _cycle_ratio(graph):
    # Old graphs omitted unresolved sites. Never infer a clean return path.
    require(graph.get("abstention_reason", "unknown") is None)
    count = graph.get("unresolved_imports")
    require(type(count) is int and count >= 0)
    edges, outside = graph["edges"], graph["outside_cycles"]
    require(type(edges) is type(outside) is int and 0 <= outside <= edges
            and 0 < edges <= graph["nodes"] * (graph["nodes"] - 1))
    return [outside, edges]


def architecture(context, repo, complexity, *, witness):
    from nico import source_acquisition_truth as acquisition
    from nico.source_function_conformance_v1 import build_conformance, SUPPORTED
    try:
        stages = context["prior_stage_results"]
        snapshot = stages["immutable_repository_snapshot"]["snapshot"]
        scan = stages["dependency_security_static_analysis"]["scanner"]
        require(scan["status"] == "complete" and scan["snapshot_match"] is True
                and scan["actual_commit_sha"] == context["commit_sha"])
        # A composed native assessment requires its own compiler-bound policy.
        require(type(scan["tools_requested"]) is list and scan["tools_requested"]
                and "cppcheck" not in scan["tools_requested"] and "cppcheck" not in scan["tools_run"])
        require(all(scan[k] == [] for k in ("failed_tools", "timed_out_tools", "unavailable_tools")))
        require(context["evidence_ledger_id"] and snapshot["exact_commit_verified"] is True)
        identity = acquisition._identity(context, snapshot, repo, complexity)
        require(identity["provider"] == "github" and repo["required_source_evidence_complete"] is True)
        manifest = repo["execution_input_manifest"]
        coverage = complexity["profile_coverage"]
        expected = acquisition._binding(identity, repo["required_source_acquisition"], manifest,
            {k: v for k, v in coverage.items() if k not in (acquisition.KEY, "acquisition_identity")})
        require(repo[acquisition.KEY] == complexity[acquisition.KEY] == expected and expected["state"] == "complete")
        profile = build_conformance(context, repo, complexity, witness=witness)
        require(profile["status"] == "qualified")
        functions = profile["combined"]
        graph = complexity[KEY]
        require(graph["version"] == VERSION and snapshot["tree_sha"] == expected["git_tree"])
        require(all(type(v) is int and v >= 0 for v in (
            graph["nodes"], graph["dynamic_modules"], coverage["eligible_source_files"])))
        paths = {p for p in manifest["inventory_paths"] if acquisition._is_source_path(p)
                 and p.lower().endswith(SUPPORTED)}
        require(paths and len(paths) == graph["nodes"] == functions["files"])
        require(graph["inputs_sha256"] == _digest({p: manifest["members"][p] for p in paths}))
        # One equally weighted ratio per concern. Duplicate sites and larger
        # function populations cannot increase a concern's weight.
        components = {"acyclic_static_pairs": _cycle_ratio(graph)}
        for dimension in ("cc", "nesting"):
            row = functions[dimension]
            require(row["measured_functions"] == functions["function_count"] > 0)
            components[dimension] = [row["conforming"], row["measured_functions"]]
        qualification = None
        if context["repository"].casefold() == "bonemantgrm/nico":
            from nico import declared_python_qualification_v2 as qualification_v2
            from nico import declared_python_readers_v2 as readers
            qualification = qualification_v2.current_qualification()
            require(qualification)
            receipt = repo["ordinary_architecture_receipt"]
            require(_digest(receipt) == repo["ordinary_declaration"]["architecture_receipt_sha256"])
            require(readers.measure.direct.projection.evaluation_input(receipt, repo, context))
            obligations = repo["ordinary_declaration"]["rules"]
            require([r["rule"] for r in obligations] == list(qualification_v2.c.RULES))
            require(all(r["outcome"] in ("pass", "violation") for r in obligations))
            components[qualification_v2.c.POLICY] = [sum(r["outcome"] == "pass" for r in obligations), len(readers.rules())]
        value = round(100 * sum(Fraction(n, d) for n, d in components.values()) / len(components))
        return dict(version=VERSION, accepted_score=value, status="scored", fallback_used=False,
                    components=components, evidence_id=complexity["evidence_id"], identity=identity,
                    qualification_sha256=qualification, evidence_ledger_id=context["evidence_ledger_id"], snapshot_commit_sha=context["commit_sha"],
                    snapshot_tree_sha=expected["git_tree"], manifest_sha256=expected["manifest_sha256"],
                    evidence_sha256=_digest([VERSION, graph, profile["inventory_sha256"], expected, components, qualification, repo.get("ordinary_declaration")]))
    except _INVALID:
        return None


def verified_workflow(repo, workflow):
    from nico import ordinary_workflow_receipt as ci
    proof = repo.get("ordinary_workflow_binding")
    if not proof:
        return workflow
    try:
        require(ci.valid_receipt(proof, _workflow_identity(repo)) and proof["version"] == ci.VERSION
                and proof["status"] == "verified" and proof["eligible"] == workflow["workflow_file_count"])
        return dict(workflow, configuration_controls=proof["configuration_controls"],
                    explicit_permissions_present=proof["explicit_permissions_present"])
    except _INVALID:
        return workflow


def same_tree_ci(repo, decision, score, contract):
    try:
        proof = repo["ordinary_workflow_binding"]
        workflow = repo["workflow_evidence"]
        require(verified_workflow(repo, workflow) is not workflow)
        require(type(score) is int and 0 <= score <= 100 and decision["version"] == VERSION)
        require(proof["identity"]["tree_sha"] == decision["snapshot_tree_sha"])
        require(proof["identity"]["commit_sha"] == decision["snapshot_commit_sha"] == contract["configuration_snapshot_sha"]
                == contract["expected_commit_sha"] == workflow["workflow_configuration_snapshot_sha"])
        require(contract["exact_configuration_match"] is True and contract["not_assessed_control_objectives"] == []
                and contract["control_objective_coverage_percent"] == 100)
        return score
    except _INVALID:
        return None


SCOPE = "Static module dependencies and function maintainability in measured Python and JavaScript/TypeScript source."
CAPACITY_SCOPE = ("Capacity estimate from static architecture (60%) and same-revision workflow configuration (40%). "
                  "Delivery speed is unmeasured.")
CI_MISSING = "Complete workflow evidence on the assessed tree is unavailable."


def _seven(assessment):
    items = assessment["sections"]
    rows = {s["id"]: s for s in items}
    require(len(items) == len(SECTIONS) and rows.keys() == SECTIONS)
    result = {}
    for name, section in rows.items():
        value = section["presented_score"]
        require(type(value) is int and 0 <= value <= 100 and section.get("exclude_from_maturity") is not True)
        require(section.get("score_status") != "NOT_SCORED" and section["score"] == value)
        for key in ("score", "source_score", "technical_score", "score_value"):
            if key in section:
                require(type(section[key]) is int and section[key] == value)
        result[name] = value
    return result


def verify_issue(record, canonical, store):
    """Recalculate from the protected persisted stage at preparation and activation."""
    from nico.source_function_witness_v1 import load_witness
    from nico.source_signal_analysis_v2 import VERSION as SIGNALS, _SOURCE_SUFFIXES, _non_production
    from nico.provider_control_objective_parity_v1 import provider_neutral_immutable_ci_score
    from nico.comprehensive_native_providers_v3 import _immutable_delivery_score
    identity, stages = record["identity"], record["stage_results"]
    context = {**identity, "prior_stage_results": stages}
    original = stages["evidence_reconciliation_and_scoring"]["assessment"]
    inputs = stages["repository_and_delivery_evidence"]
    repo = inputs["repository_evidence"]
    proof = architecture(context, repo, inputs["complexity_evidence"], witness=load_witness(store, context))
    require(proof is not None)
    for k in ("run_id", "repository", "commit_sha", "evidence_ledger_id"):
        require(canonical["identity"][k] == identity[k])
    signals = repo["code_signal_evidence"]
    require(signals["analysis_version"] == SIGNALS and signals["snapshot_commit_sha"] == identity["commit_sha"]
            and signals["executable_source_only"] is True and signals["comments_and_strings_excluded"] is True
            and type(signals["risk_pattern_hits"]) is int and signals["risk_pattern_hits"] >= 0)
    from pathlib import PurePosixPath
    from nico.full_assessment_complexity_evidence import _is_source_path
    require(any(_is_source_path(path) and not _non_production(path) and member["bytes"] > 0
                and PurePosixPath(path).suffix.casefold() in _SOURCE_SUFFIXES
                for path, member in repo["execution_input_manifest"]["members"].items()))
    scores = _seven(original)
    require(scores == _seven(canonical["assessment"]))
    require(scores["code_audit"] == 96 - min(48, signals["risk_pattern_hits"] * 8))
    sections = {row["id"]: row for row in original["sections"]}
    require(_digest(sections["architecture_debt"]["score_input_provenance"]) == _digest(proof))
    require(scores["architecture_debt"] == proof["accepted_score"])
    workflow = verified_workflow(repo, repo["workflow_evidence"])
    ci, _, _, contract = provider_neutral_immutable_ci_score(workflow, identity["commit_sha"])
    require(same_tree_ci(repo, proof, ci, contract) == scores["ci_cd"])
    delivery = sections["velocity_complexity"]["score_contract"]
    require(delivery["version"] == CAPACITY and delivery["architecture_sha256"] == proof["evidence_sha256"]
            and delivery["workflow_sha256"] == _digest(repo["ordinary_workflow_binding"]))
    require(_immutable_delivery_score(proof["accepted_score"], ci, {}, workflow)[0] == scores["velocity_complexity"])
    return scores
