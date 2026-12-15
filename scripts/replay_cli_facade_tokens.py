"""Independent token replay of NICO's exact, narrow CLI import contract.

No AST parser, target imports, score decision, network, or application run.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tokenize

_COMMIT = "3651e708d577bd935381ecfa955af41b23ce75df"
_TREE = "3c05b2192f3594970237e0ecf2adaf5cbf226ac0"
_RULE = "test_cli_module_is_a_compatibility_facade_not_an_operational_monolith"
_CONTRACT = "tests/test_cli_compatibility_facade.py"
_FACADE = "nico/cli.py"
_PINS = {
    _CONTRACT: ("bfc3d069a9cf2fb31572f76c65378b9f898ef8a4",
                "ac35f84fbd73b012ef8adfff6f4ea40cb76835c549df0693f9fe39013791b40e"),
    _FACADE: ("db776c69a3416a3d7d137b82122c8a8977da619e",
              "6922e571c87eebf26d456d4c0dae42ec2fd23124004961e383aed04ab0cc9982"),
}


def _git(*args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "--no-lazy-fetch", *args],
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
    )


def _source(path):
    oid, digest = _PINS[path]
    if _git("ls-tree", "--full-tree", _TREE, "--", path) != f"100644 blob {oid}\t{path}\n".encode():
        raise ValueError("exact file unavailable")
    raw = _git("cat-file", "blob", oid)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("file mismatch")
    return raw.decode("utf-8")


def _top_level_imports(source):
    tokens = tuple(tokenize.generate_tokens(io.StringIO(source).readline))
    for i, item in enumerate(tokens):
        if item.type != tokenize.NAME or item.string != "from" or item.start[1] != 0:
            continue
        cursor = i + 1
        parts = []
        while cursor + 1 < len(tokens) and tokens[cursor].type == tokenize.NAME:
            parts.append(tokens[cursor].string)
            cursor += 1
            if tokens[cursor].type == tokenize.NAME and tokens[cursor].string == "import":
                yield ".".join(parts), item.start[0]
                break
            if tokens[cursor].type != tokenize.OP or tokens[cursor].string != ".":
                break
            cursor += 1


def replay():
    if _git("rev-parse", "--verify", _COMMIT + "^{tree}") != (_TREE + "\n").encode():
        raise ValueError("exact tree unavailable")
    contract, source = _source(_CONTRACT), _source(_FACADE)
    lines = source.splitlines()
    imports = tuple(_top_level_imports(source))
    within = False
    rows = []
    for number, line in enumerate(contract.splitlines(), 1):
        if not within:
            within = line.startswith(f"def {_RULE}(")
            continue
        if line and not line.startswith(" "):
            break
        match = re.fullmatch(r'    assert "(from [A-Za-z_][\w.]* import [^"\\]+)" in source', line)
        if match:
            literal = match[1]
            module = literal.split()[1]
            rows.append({"contract_line": number, "required_literal": literal, "module": module,
                         "literal_present": literal in source,
                         "observed_import_lines": [n for name, n in imports
                                                   if name == module and lines[n - 1].startswith(literal)]})
    if len(rows) != 8 or len({r["module"] for r in rows}) != 8:
        raise ValueError("contract not reproduced")
    return {
        "scope": "NICO CLI facade positive import literals only", "repository": "BoneManTGRM/NICO",
        "revision": _COMMIT, "tree": _TREE, "contract_function": _RULE,
        "blobs": {p: {"git_oid": oid, "sha256": sha} for p, (oid, sha) in _PINS.items()},
        "observations": rows,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(replay(), indent=2, sort_keys=True))
    except (ValueError, OSError, tokenize.TokenError, subprocess.SubprocessError):
        sys.exit("CLI token evidence unavailable: exact local objects or contract not verified.")
