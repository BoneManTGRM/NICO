"""Independent, in-memory direct-import check for the NICO local-scan boundary.

The caller binds the inventory and rule set. This pass uses lexical import
statements in every suite, without loading modules or following re-exports.
"""
import ast
import io
import re
import tokenize
import unicodedata


def _decode(raw):
    if type(raw) is not bytes:
        raise ValueError("missing source")
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    # Check coding cookies without looking up a codec named by the source.
    for line in text.split("\n", 2)[:2]:
        if not re.match(r"^[ \t\f]*(#|$)", line):
            break
        cookie = re.match(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)", line, re.ASCII)
        if cookie:
            if cookie[1].lower().replace("_", "-") not in ("utf-8", "utf8"):
                raise ValueError("unsupported encoding")
            break
    return text


def _statements(text):
    """Collect through logical newlines, including inline suites and continuations."""
    words = []
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.ERRORTOKEN:
            raise ValueError("unsupported token")
        if token.type in (tokenize.COMMENT, tokenize.NL):
            continue
        if token.type in (tokenize.NEWLINE, tokenize.ENDMARKER) or token.string == ";":
            if words:
                yield line, words
                words = []
        elif words or (token.type == tokenize.NAME and token.string in ("from", "import")):
            # 'yield from' is an expression, never an import. Ignore it below.
            if not words:
                line = token.start[0]
            words.append(unicodedata.normalize("NFKC", token.string))


def _names(words):
    """Discard aliases and optional parentheses after syntax validation."""
    parts = []
    alias = False
    for word in words + [","]:
        if word == ",":
            if parts:
                yield "".join(parts)
            parts = []
            alias = False
        elif word == "as":
            alias = True
        elif not alias and word not in ("(", ")"):
            parts.append(word)


def _imports(text):
    for line, words in _statements(text):
        if words[0] == "from" and "import" not in words:
            continue  # yield from
        split = words.index("import")
        base = "".join(words[1:split]) if split else None
        for name in _names(words[split + 1:]):
            yield line, base, name


def _classify(base, name, target):
    package, short = target.split(".")
    module = name if base is None else base
    if module.startswith("."):
        module = package + module.rstrip(".")
    if module == target:
        return "lines"
    folded = module.casefold()
    if folded == package.casefold() and base and name.casefold() in ("*", short.casefold()):
        return "uncertain_lines"
    if base and base.startswith(".."):
        folded = base.lstrip(".").casefold()
        if folded in ("", package.casefold()) and name.casefold() in ("*", short.casefold()):
            return "uncertain_lines"
    for spelling in (target.casefold(), short.casefold()):
        if folded == spelling or folded.startswith(spelling + "."):
            return "uncertain_lines"
    return None


def _dynamic(tree):
    """Conservatively retain possible loader aliases across scopes and rebinding."""
    loaders = {"__import__", "import_module"}
    assignments = []
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                if item.name.split(".")[-1] in ("import_module", "__import__"):
                    loaders.add(item.asname or item.name)
        elif isinstance(node, ast.Assign):
            assignments.extend((target, node.value) for target in node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
            assignments.append((node.target, node.value))
        elif isinstance(node, ast.Call):
            calls.append(node)

    def loader(expr):
        if isinstance(expr, ast.Name):
            return expr.id in loaders
        if isinstance(expr, ast.Attribute):
            return expr.attr in ("__import__", "import_module")
        return (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
                and expr.func.id == "getattr" and len(expr.args) >= 2
                and isinstance(expr.args[1], ast.Constant)
                and expr.args[1].value in ("import_module", "__import__"))

    while True:
        before = len(loaders)
        for target, value in assignments:
            if isinstance(target, ast.Name) and loader(value):
                loaders.add(target.id)
        if len(loaders) == before:
            break
    return sorted({call.lineno for call in calls if loader(call.func)})


def inspect_source(raw: bytes, rules: list[dict]) -> list[dict]:
    """Report sorted unique statement lines in the caller's frozen rule order."""
    try:
        text = _decode(raw)
        tree = ast.parse(text)
        dynamic = _dynamic(tree)
        imports = list(_imports(text))
        rows = []
        if not rules:
            raise ValueError("missing rules")
        for rule in rules:
            target = rule["base"]
            if not re.fullmatch(r"nico\.[a-z_][a-z_0-9]*", target) or not rule["rule"]:
                raise ValueError("unsupported rule")
            hits = {"lines": set(), "uncertain_lines": set()}
            for line, base, name in imports:
                kind = _classify(base, name, target)
                if kind:
                    hits[kind].add(line)
            rows.append(dict(rule=rule["rule"], lines=sorted(hits["lines"]),
                             uncertain_lines=sorted(hits["uncertain_lines"]),
                             dynamic_lines=dynamic.copy()))
        return rows
    except (SyntaxError, tokenize.TokenError, RecursionError, ValueError, KeyError,
            TypeError, OverflowError):
        raise ValueError("unsupported countercheck input") from None


def verdict(row, obligation):
    """Decide the lexical observation independently of the AST matcher."""
    if row["lines"] and obligation == "forbid":
        return "violation"
    if row["dynamic_lines"] or row["uncertain_lines"]:
        return "unresolved"
    if obligation == "require" and not row["lines"]:
        return "violation"
    return "pass"
