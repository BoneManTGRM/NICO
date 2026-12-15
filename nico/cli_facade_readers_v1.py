"""Read the pinned CLI policy and facade in memory. No imports of assessed code.

These are observations of two blobs, not evidence of acquisition or run
identity. The separate protected stage binding must verify both of those.
"""
from __future__ import annotations

import ast
import hashlib
import io
import re
import tokenize

from nico import cli_facade_admission_v1 as contract


def _check(raw: bytes, size: int, path: str) -> str:
    if type(raw) is not bytes or len(raw) != size:
        raise ValueError("unexpected_size")
    pin = contract._identity()["blobs"][path]
    if hashlib.sha256(raw).hexdigest() != pin["sha256"]:
        raise ValueError("content_mismatch")
    oid = hashlib.sha1(b"blob %d\0" % size + raw, usedforsecurity=False).hexdigest()
    if oid != pin["git_oid"]:
        raise ValueError("git_identity_mismatch")
    return raw.decode("utf-8")


def _ast_reader(policy: str, source: str) -> dict:
    identity = contract._identity()
    function, = (item for item in ast.parse(policy).body
                 if isinstance(item, ast.FunctionDef) and item.name == identity["contract_function"])
    imports = [item for item in ast.parse(source).body if isinstance(item, ast.ImportFrom) and item.level == 0]
    rows = []
    for node in function.body:
        if not isinstance(node, ast.Assert):
            continue
        expr = node.test
        if not (isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.In)
                and isinstance(expr.left, ast.Constant) and type(expr.left.value) is str
                and isinstance(expr.comparators[0], ast.Name) and expr.comparators[0].id == "source"):
            raise ValueError("unexpected_assertion")
        literal = expr.left.value
        module = literal.split()[1]
        rows.append({
            "contract_line": node.lineno, "required_literal": literal, "module": module,
            "literal_present": literal in source,
            "observed_import_lines": [item.lineno for item in imports if item.module == module
                                      and (ast.get_source_segment(source, item) or "").startswith(literal)],
        })
    return {**identity, "observations": rows}


def _token_reader(policy: str, source: str) -> dict:
    identity = contract._identity()
    lines = source.splitlines()
    sites = []
    for item in tokenize.generate_tokens(io.StringIO(source).readline):
        if item.type == tokenize.NAME and item.string == "from" and item.start[1] == 0:
            line = item.start[0]
            header = re.match(r"from ([A-Za-z_][\w.]*) import ", lines[line - 1])
            if header:
                sites.append((header[1], line))
    rows = []
    within = False
    for number, text in enumerate(policy.splitlines(), 1):
        if not within:
            within = text.startswith(f"def {identity['contract_function']}(")
            continue
        if text and not text.startswith(" "):
            break
        match = re.fullmatch(r'    assert "(from ([A-Za-z_][\w.]*) import [^"\\]+)" in source', text)
        if match:
            literal, module = match.groups()
            rows.append({
                "contract_line": number, "required_literal": literal, "module": module,
                "literal_present": literal in source,
                "observed_import_lines": [line for name, line in sites if name == module
                                          and lines[line - 1].startswith(literal)],
            })
    return {**identity, "observations": rows}


def read_cli_facade_pair(*, contract_bytes: bytes, facade_bytes: bytes) -> tuple[dict | None, dict | None]:
    """Both validated direct reader outputs or two absent results. No single-reader fallback."""
    try:
        policy = _check(contract_bytes, 4746, contract._CONTRACT)
        source = _check(facade_bytes, 4194, contract._FACADE)
        lines = contract_bytes.splitlines(keepends=True)
        if (hashlib.sha256(b"".join(lines[15:39])).hexdigest() != contract._FUNCTION_SHA256
                or hashlib.sha256(b"".join(lines[18:26])).hexdigest() != contract._RULES_SHA256):
            return None, None
        left, right = _ast_reader(policy, source), _token_reader(policy, source)
        if contract.admit_cli_facade_imports(ast_replay=left, token_replay=right)["status"] == "source_match":
            return left, right
    except (ValueError, TypeError, KeyError, IndexError, SyntaxError, tokenize.TokenError, RecursionError):
        pass
    return None, None


def admit_cli_facade_bytes(*, contract_bytes: bytes, facade_bytes: bytes) -> dict:
    left, right = read_cli_facade_pair(contract_bytes=contract_bytes, facade_bytes=facade_bytes)
    return contract.admit_cli_facade_imports(ast_replay=left, token_replay=right)
