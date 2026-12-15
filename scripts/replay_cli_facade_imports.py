"""Replay only the eight positive CLI facade import literals at one NICO revision.

Run with python -I scripts/replay_cli_facade_imports.py in a local NICO Git repo.
No target module is loaded. This does not evaluate forbidden edges, runtime
exports, other revisions, or any approval or scoring policy.
"""
from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys

REVISION = "3651e708d577bd935381ecfa955af41b23ce75df"
TREE = "3c05b2192f3594970237e0ecf2adaf5cbf226ac0"
CONTRACT = "tests/test_cli_compatibility_facade.py"
FACADE = "nico/cli.py"
RULE = "test_cli_module_is_a_compatibility_facade_not_an_operational_monolith"
BLOBS = {
    CONTRACT: (
        "bfc3d069a9cf2fb31572f76c65378b9f898ef8a4",
        "ac35f84fbd73b012ef8adfff6f4ea40cb76835c549df0693f9fe39013791b40e",
    ),
    FACADE: (
        "db776c69a3416a3d7d137b82122c8a8977da619e",
        "6922e571c87eebf26d456d4c0dae42ec2fd23124004961e383aed04ab0cc9982",
    ),
}


def _git(*args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-replace-objects", "--no-lazy-fetch", *args],
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
    )


def _read(path: str) -> str:
    oid, digest = BLOBS[path]
    entry = _git("ls-tree", "--full-tree", TREE, "--", path)
    if entry != f"100644 blob {oid}\t{path}\n".encode():
        raise ValueError("unmatched Git entry")
    raw = _git("cat-file", "blob", oid)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("unmatched content")
    return raw.decode("utf-8")


def replay() -> dict:
    if _git("rev-parse", "--verify", REVISION + "^{tree}") != TREE.encode() + b"\n":
        raise ValueError("unmatched revision")
    contract = ast.parse(_read(CONTRACT))
    source = _read(FACADE)
    imports = [n for n in ast.parse(source).body if isinstance(n, ast.ImportFrom)]
    function, = (n for n in contract.body if isinstance(n, ast.FunctionDef) and n.name == RULE)
    rows = []
    for node in function.body:
        if not isinstance(node, ast.Assert):
            continue
        expr = node.test
        if not (isinstance(expr, ast.Compare) and len(expr.ops) == 1
                and isinstance(expr.ops[0], ast.In)
                and isinstance(expr.comparators[0], ast.Name)
                and expr.comparators[0].id == "source"
                and isinstance(expr.left, ast.Constant) and isinstance(expr.left.value, str)):
            raise ValueError("unrecognized contract")
        literal = expr.left.value
        module = literal.split()[1]
        rows.append({
            "contract_line": node.lineno,
            "required_literal": literal,
            "module": module,
            "literal_present": literal in source,
            "observed_import_lines": [
                n.lineno for n in imports if n.level == 0 and n.module == module
                and (ast.get_source_segment(source, n) or "").startswith(literal)
            ],
        })
    if len({row["module"] for row in rows}) != 8 or len(rows) != 8:
        raise ValueError("incomplete contract")
    return {
        "scope": "NICO CLI facade positive import literals only",
        "repository": "BoneManTGRM/NICO", "revision": REVISION, "tree": TREE,
        "blobs": {p: {"git_oid": oid, "sha256": sha} for p, (oid, sha) in BLOBS.items()},
        "contract_function": RULE, "observations": rows,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(replay(), sort_keys=True, indent=2))
    except (ValueError, OSError, SyntaxError, subprocess.SubprocessError):
        sys.exit("CLI evidence unavailable: exact local objects or contract not verified.")
