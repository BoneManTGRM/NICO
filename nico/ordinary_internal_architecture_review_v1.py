"""Second source-only review of one declared Python import-base restriction.

This is an internal evidence reader, not a scorer, authorization, repository
policy inference, runtime import resolver, or verdict about absent edges.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re

from nico import ordinary_architecture_boundary_v1 as boundary
from nico.ordinary_architecture_receipt import build_receipt, evaluation_input, valid_receipt
from nico.snapshot_execution_inputs import matches_tree, raw_input_record

VERSION = "nico.internal-python-architecture-review.v1"
_POLICY = "nico.declared-python-import-base.v1"
_MAX_SOURCE_BYTES = 128 * 1024


def _verdict(reason, **proof):
    return {
        "version": VERSION,
        "status": "contradicted" if proof else "unknown",
        "reason": reason,
        "score_effect": "none",
        **proof,
    }


def review_declared_edge(*, receipt, repository_evidence, context, protected_profile, raw_source,
                         declaration, trusted_declaration_sha256, line):
    """Reproduce one witness from bytes without executing or importing target code.

    The caller must supply original protected inputs and a declaration digest from
    trusted versioned policy, never from the requester or the assessed checkout.
    This check does not infer a rule or certify that all imports are resolved.
    """
    try:
        fields = {"version", "repository", "commit_sha", "tree_sha", "source", "target"}
        if type(declaration) is not dict or set(declaration) != fields:
            return _verdict("explicit_rule_missing")
        if (any(type(v) is not str or not v or len(v) > 512 for v in declaration.values())
                or declaration["version"] != _POLICY
                or type(trusted_declaration_sha256) is not str
                or re.fullmatch("[0-9a-f]{64}", trusted_declaration_sha256) is None
                or hashlib.sha256(json.dumps(declaration, separators=(",", ":"), sort_keys=True)
                                  .encode()).hexdigest() != trusted_declaration_sha256):
            return _verdict("explicit_rule_unverified")
        identity = {k: context.get(k) for k in ("run_id", "repository", "customer_id", "project_id",
                                               "commit_sha", "snapshot_id", "tree_sha")}
        if (any(declaration[k] != identity[k] for k in ("repository", "commit_sha", "tree_sha"))
                or not valid_receipt(receipt, identity)
                or type(line) is not int or not 1 <= line <= _MAX_SOURCE_BYTES):
            return _verdict("scope_unverified")
        observation = repository_evidence["architecture_evidence"]["source_observation"]
        if build_receipt(identity, protected_profile, observation) != receipt:
            return _verdict("tree_population_unverified")
        tree_entries = protected_profile["raw_blob_inventory"]
        projected = evaluation_input(receipt, repository_evidence, context)
        if projected is None:
            return _verdict("source_observation_unverified")
        source, target = declaration["source"], declaration["target"]
        modules = projected["source_modules"]
        if (source == target or source not in modules or target not in modules
                or any(modules[p]["language"] != "python" for p in (source, target))
                or not source.endswith(".py") or not target.endswith(".py")
                or not any((e["source"], e["target"], e["line"]) == (source, target, line)
                           for e in projected["python_import_base_matches"])):
            return _verdict("declared_witness_not_established")
        if (type(raw_source) is not bytes or not 0 < len(raw_source) <= _MAX_SOURCE_BYTES
                or b"\0" in raw_source):
            return _verdict("original_bytes_unavailable")
        raw = raw_input_record(raw_source)
        if raw["sha256"] != modules[source]["sha256"] or not matches_tree(raw, tree_entries[source]):
            return _verdict("original_bytes_mismatch")
        base = target.removesuffix("/__init__.py") if target.endswith("/__init__.py") else target.removesuffix(".py")
        parts = base.split("/")
        if len(parts) < 2 or any(not p.isidentifier() for p in parts):
            return _verdict("import_base_outside_review_scope")
        packages = ["/".join(parts[:i]) for i in range(1, target.count("/") + 1)]
        if (any(package + "/__init__.py" not in modules for package in packages)
                or not boundary._unique_target(boundary._package_index(tree_entries, packages), target)):
            return _verdict("package_identity_ambiguous")
        # Avoid treating a conflicting source encoding as a verified witness.
        # Do not look up arbitrary declared codecs from audited source.
        physical_lines = raw_source.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n", 2)[:2]
        if any(re.match(rb"^[ \t\f]*#.*?coding[:=]", row) for row in physical_lines):
            return _verdict("source_encoding_outside_review_scope")
        dotted = ".".join(parts)
        # The edge summary coalesces bases sharing a line and target. Never
        # borrow a relative site's resolution for an absolute declaration.
        sites = [row for row in projected["import_classifications"]
                 if (row["source"], row["line"], row["base"]) == (source, line, dotted)]
        if (len(sites) != 1 or sites[0]["classification"] != "verified_internal"
                or sites[0]["target"] != target):
            return _verdict("declared_witness_not_established")
        parsed = ast.parse(raw_source.decode("utf-8"))
        observations = 0
        for node in ast.walk(parsed):
            if getattr(node, "lineno", None) != line:
                continue
            if isinstance(node, ast.Import):
                observations += sum(alias.name == dotted for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == dotted:
                observations += len(node.names)
        if not observations or observations != sites[0]["observations"]:
            return _verdict("independent_read_not_confirmed")
        return _verdict("declared_import_base_reproduced", source=source, target=target,
                        line=line, base=dotted, observations=observations, receipt_sha256=receipt["digest"],
                        declaration_sha256=trusted_declaration_sha256,
                        source_sha256=raw["sha256"], target_sha256=modules[target]["sha256"])
    except (AttributeError, KeyError, TypeError, ValueError, SyntaxError, RecursionError, OverflowError):
        return _verdict("protected_evidence_invalid")
