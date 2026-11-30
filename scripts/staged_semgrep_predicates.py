"""Necessary conditions for the three reviewed Semgrep CE 1.185.0 taint rules.

A nonempty reason identifies a reproducible exclusion on the exact target bytes.
Every other result requires an ordinary run of the original unchanged rule.
"""

import ast
import functools
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import tokenize
import unicodedata
import warnings


SUPPORTED_VERSION = "1.185.0"
PYTHON_RULE = "python.boto3.security.hardcoded-token.hardcoded-token"
REACT_RULE = "typescript.react.security.audit.react-unsanitized-method.react-unsanitized-method"
BROWSER_RULE = "javascript.browser.security.raw-html-concat.raw-html-concat"
RULE_HASHES = {
    PYTHON_RULE: "1ccd8d7d68286e0b2cf2e0f8c8ade473b0182265164edbfe690ef424c79f4cca",
    REACT_RULE: "c6ba510bb691adbd7985caf274f2be64ce8824db67007dd9116dcbceaec2ada9",
    BROWSER_RULE: "1987e15698b41b0e7551d59070826c95cfff4b9968633220b4a1d916507e6dc5",
}

_AWS_KEYWORDS = ("aws_session_token", "aws_access_key_id", "aws_secret_access_key")


def _python_reason(target):
    # Each sink alternative binds $TOKEN to an actual keyword argument name,
    # then tests that name against one of these three strings. Inspect every
    # spelling (even comments/strings) so ambiguities keep the ordinary rule.
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(target).readline)
        text = target.decode(encoding)
        normalized = unicodedata.normalize("NFKC", text)
        if any(name in text or name in normalized for name in _AWS_KEYWORDS):
            return None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            warnings.simplefilter("ignore", DeprecationWarning)
            tree = ast.parse(target)
        if any(isinstance(node, ast.keyword) and node.arg
               and node.arg.startswith(_AWS_KEYWORDS) for node in ast.walk(tree)):
            return None
    except (ArithmeticError, LookupError, RecursionError, SyntaxError, UnicodeError, ValueError):
        return None
    return "python-credential-keyword-absent"


# This is the stock semgrep-core from the official manylinux x86-64 1.185.0 wheel.
# Other installations still scan every applicable target with its original rule.
_CORE_HASH = "38fd08794fa488263b4a324f1b71eb6c0817f0ddaff372d46fe3629b3f78672d"
_OUTPUT_LIMIT = 12 * 1024 * 1024
_JS_ESCAPES = re.compile(rb"\\(?:[ux0-7]|[\r\n]|\xe2\x80[\xa8\xa9])")
_COUNTER = re.compile(rb";[ \t]*([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*\+=[ \t]*1[ \t]*\)")
_METHODS = ("write", "insertAdjacentHTML")


@functools.lru_cache(maxsize=4)
def _core_verified(path, file_identity):
    with open(path, "rb") as binary:
        return hashlib.file_digest(binary, "sha256").hexdigest() == _CORE_HASH


_PYTHON_PARSE_CACHE = {}


def _verified_core(core):
    if not core:
        return None
    binary = Path(core).resolve(strict=True)
    status = binary.stat()
    identity = (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns)
    if _core_verified(binary, identity):
        return binary, identity
    return None


def _python_parse_batch(binary, checks):
    # Stock Test_parsing calls Parse_target.parse_and_resolve_name on each
    # argument. Missing, skipped, malformed and timed-out projects cannot
    # satisfy these per-file requirements. "Untranslated nodes" is a generic
    # AST translation metric. Keyword absence is proven independently in the
    # original text and the CPython AST.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run([binary, "-json", "-lang", "python", "-parsing_stats", *checks],
                                stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=90,
                                preexec_fn=_limit_native_output)
        if result.returncode or not 0 < out.tell() < _OUTPUT_LIMIT or err.tell() >= _OUTPUT_LIMIT:
            return set()
        out.seek(0)
        report = json.load(out)
    projects = report["projects"]
    if (report["language"] != "Python" or not isinstance(projects, list)
            or len(projects) != len(checks) or {p["name"] for p in projects} != set(checks)
            or report["global"]["file_count"] != len(checks)):
        return set()
    return {p["name"] for p in projects
            if p["file_count"] == 1 and p["error_file_count"] == p["error_line_count"] == 0
            and p["parsing_rate"] == 1 and p["total_node_count"] > 0}


def prepare_python_parses(core, paths):
    """Prime per-file stock Python parse checks. Unconfirmed paths run normally."""
    try:
        verified = _verified_core(core)
        if verified is None:
            return
        binary, identity = verified
        checks = {}
        for supplied in paths:
            path = Path(supplied).resolve(strict=True)
            digest = hashlib.sha256(path.read_bytes()).digest()
            key = (identity, path, digest)
            if key not in _PYTHON_PARSE_CACHE:
                checks[str(path)] = key
    except (OSError, TypeError, ValueError):
        return
    names = sorted(checks)
    for offset in range(0, len(names), 32):
        batch = names[offset:offset + 32]
        try:
            successes = _python_parse_batch(binary, batch)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError,
                KeyError, IndexError, RecursionError):
            successes = set()
        for name in batch:
            key = checks[name]
            try:
                unchanged = hashlib.sha256(Path(name).read_bytes()).digest() == key[2]
            except OSError:
                unchanged = False
            _PYTHON_PARSE_CACHE[key] = unchanged and name in successes


def _python_parse_confirmed(core, target_path, target):
    if not core or not target_path:
        return False
    try:
        verified = _verified_core(core)
        if verified is None:
            return False
        _, identity = verified
        path = Path(target_path).resolve(strict=True)
        if path.read_bytes() != target:
            return False
        key = (identity, path, hashlib.sha256(target).digest())
        if key not in _PYTHON_PARSE_CACHE:
            prepare_python_parses(core, [path])
        return _PYTHON_PARSE_CACHE.get(key, False)
    except (OSError, TypeError, ValueError):
        return False


def _safe_import(identifier):
    # A bare call of a named import can be reified as a qualified method by
    # the stock matcher. Accept just the unaliased, two-component ordinary
    # import whose qualifier cannot satisfy the literal document receiver.
    try:
        (name, _), info = identifier
        resolved, _ = info["id_resolved"]["ref@"]["some"]
        qualifier, member = resolved["ImportedEntity"]
        return (isinstance(qualifier, str) and re.fullmatch(r"[\w$-]+", qualifier)
                and "document" not in qualifier and member == name
                and name.startswith("write") and not qualifier.startswith(_METHODS)
                and info["id_svalue"] == {"ref@": "Unknown"}
                and info["id_resolved_alternative"] == {"ref@": []})
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _react_absent(node):
    if isinstance(node, str):
        return not node.startswith(_METHODS)
    if isinstance(node, list):
        return all(_react_absent(item) for item in node)
    if not isinstance(node, dict):
        return True
    if "FDynamic" in node or "ImportAll" in node:
        return False
    if "Direct" in node and _safe_import(node["Direct"]):
        return len(node) == 1
    if "Call" in node:
        callee, args = node["Call"]
        if callee.keys() == {"N"} and callee["N"].keys() == {"Id"} and _safe_import(callee["N"]["Id"]):
            return len(node) == 1 and _react_absent(args)
        if "ArrayAccess" in callee:
            return False
    if "FN" in node:
        # Unknown computed or reified field values cannot prove absence.
        if node["FN"].keys() != {"Id"}:
            return False
        _, info = node["FN"]["Id"]
        resolved = info["id_resolved"]["ref@"]
        if resolved is not None:
            kind, symbol = resolved["some"]
            if kind not in ("LocalVar", "Global", "Parameter") or type(symbol) is not int:
                return False
        if (info["id_svalue"] != {"ref@": "Unknown"}
                or info["id_resolved_alternative"] != {"ref@": []}):
            return False
    return all(_react_absent(item) for item in node.values())


def _counter_increment(assignment):
    # The JS front end lowers "i += 1" to "i = i + 1". Bare i and the
    # literal 1 have no tag text for the rule's nested generic formula.
    try:
        left, _, right = assignment
        name = left["N"]["Id"][0][0]
        operation, args = right["Call"]
        first, second = args
        use, info = first["Arg"]["N"]["Id"]
        numeric = second["Arg"]["L"]["Float"]
        if (operation == {"Special": [{"Op": "Plus"}, "()"]} and use[0] == name
                and info["id_svalue"] == {"ref@": "Unknown"}
                and numeric == [{"some": 1}, "()"]):
            return name
    except (KeyError, TypeError, ValueError):
        pass
    return None


def _browser_absent(tree, target):
    # Match both the original source spelling and the named AST, where string
    # escapes, imports and aliases have been resolved. Every joined-array sink
    # requires "join"; the other alternatives require plus or plus-assignment.
    if b"join" in target:
        return False
    operations = 0
    increments = []
    pending = [tree]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if "join" in item:
                return False
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            if "FDynamic" in item or "AssignOp" in item or "ImportAll" in item:
                return False
            if item.get("Op") == "Plus":
                operations += 1
            if "Assign" in item:
                name = _counter_increment(item["Assign"])
                if name is not None:
                    increments.append(name)
            pending.extend(item.values())
    source_increments = [name.decode("ascii") for name in _COUNTER.findall(target)]
    return (target.count(b"+") == operations == len(increments)
            and sorted(source_increments) == sorted(increments))


def _limit_native_output():
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (_OUTPUT_LIMIT, _OUTPUT_LIMIT))


@functools.lru_cache(maxsize=256)
def _named_reasons(core, target_path, fingerprint, analyzer, target):
    # Dumping the named AST uses the native frontend and name resolver, without
    # invoking Semgrep's rule matcher. A parser warning, failed parse, transient
    # output or unrecognized shape always selects the original scan.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.run([core, "-lang", analyzer, "-json", "-dump_named_ast", target_path],
                              stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=15,
                              preexec_fn=_limit_native_output)
        if proc.returncode or err.tell() or not 0 < out.tell() < _OUTPUT_LIMIT:
            return False, False
        out.seek(0)
        tree = json.load(out)
    if tree.keys() != {"Pr"} or not isinstance(tree["Pr"], list) or Path(target_path).read_bytes() != target:
        return False, False
    return _react_absent(tree), _browser_absent(tree, target)


def _javascript_reason(rule_id, analyzer, core, target_path, target):
    if not core or not target_path or not target or _JS_ESCAPES.search(target):
        return None
    try:
        target.decode("utf-8", errors="strict")
        path = Path(target_path).resolve(strict=True)
        if path.read_bytes() != target:
            return None
        verified = _verified_core(core)
        if verified is None:
            return None
        core, identity = verified
        react, browser = _named_reasons(core, path, identity, analyzer, target)
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError,
            KeyError, IndexError, RecursionError):
        return None
    if rule_id == REACT_RULE and react:
        return "js-dom-sink-method-absent"
    if rule_id == BROWSER_RULE and browser:
        return "js-html-concat-operation-absent"
    return None


def exclusion_reason(rule: dict, engine_version: str, target: bytes, analyzer: str,
                     *, core=None, target_path=None) -> str | None:
    """Return the verified exclusion reason, or None to run the original rule."""
    if engine_version != SUPPORTED_VERSION or not isinstance(rule, dict) or not isinstance(target, bytes):
        return None
    rule_id = rule.get("id")
    if not isinstance(rule_id, str) or rule_id not in RULE_HASHES:
        return None
    try:
        encoded = json.dumps(rule, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    except (TypeError, ValueError, RecursionError):
        return None
    if hashlib.sha256(encoded).hexdigest() != RULE_HASHES[rule_id]:
        return None
    if rule_id == PYTHON_RULE and analyzer == "python":
        reason = _python_reason(target)
        return reason if reason and _python_parse_confirmed(core, target_path, target) else None
    if rule_id in (REACT_RULE, BROWSER_RULE) and analyzer in ("js", "ts"):
        return _javascript_reason(rule_id, analyzer, core, target_path, target)
    return None
