"""Private NICO v4 evidence reconciliation. Run this trusted file with python -I -S."""

from __future__ import annotations

import sys

if __name__ == "__main__" and not (sys.flags.isolated and sys.flags.no_site):
    raise SystemExit("Run the trusted producer with python -I -S")

import argparse
import ast
from collections import Counter, defaultdict
from collections.abc import Iterator
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import unicodedata
import warnings

_RECEIPT = "nico.ordinary-architecture-receipt.v4"
_INPUT = "nico.architecture-evaluator-input.v2"
_REFERENCE = "nico.architecture-origin-reference.v1"
_ORIGINS = "nico.architecture-static-origins.v1"
_NICO = "BoneManTGRM/NICO"
_FOCUS = ("nico/snapshot_execution_inputs.py", 9, "hashlib")

_REGULAR = {"100644", "100755"}
_TYPES = {"040000": "tree", "160000": "commit", "120000": "blob", **dict.fromkeys(_REGULAR, "blob")}
_ENV = {
    "PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
    "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
}


def _command(repo, *args):
    # Explicit git-dir prevents accidental discovery of a parent repository.
    directory = repo / ".git"
    return ["git", "--git-dir", str((directory if directory.exists() else repo).absolute()),
            "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", *args]


def _git(repo, *args):
    result = subprocess.run(_command(repo, *args), env=_ENV, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("snapshot_git_read_failed")
    return result.stdout


def _oid(value, size=40):
    return (isinstance(value, str) and len(value) == size
            and re.fullmatch("[0-9a-f]+", value) is not None and bool(value.strip("0")))


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(value):
    return hashlib.sha256(_encode(value)).hexdigest()


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate_json_key")
    return result


def _pinned(path, pin, repo):
    _require(not path.is_symlink() and path.is_file() and not path.resolve().is_relative_to(repo),
             "private_input_required")
    raw = path.read_bytes()
    _require(_oid(pin, 64) and hashlib.sha256(raw).hexdigest() == pin, "independent_pin_mismatch")
    document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _require(isinstance(document, dict), "invalid_document")
    _encode(document)  # Also reject non-finite JSON numbers.
    return document


def _verify(kind, oid, raw):
    digest = hashlib.sha1(f"{kind} {len(raw)}\0".encode(), usedforsecurity=False)
    digest.update(raw)
    if digest.hexdigest() != oid:
        raise ValueError("snapshot_object_mismatch")


def read_inventory(repo: Path, commit: str, tree: str) -> dict[str, tuple[str, str]]:
    if not _oid(commit) or not _oid(tree):
        raise ValueError("snapshot_invalid_pin")
    raw = _git(repo, "cat-file", "commit", commit)
    _verify("commit", commit, raw)
    if not raw.startswith(f"tree {tree}\n".encode()):
        raise ValueError("snapshot_tree_mismatch")

    records = _git(repo, "ls-tree", "--full-tree", "-rtz", tree).split(b"\0")
    if records.pop():
        raise ValueError("snapshot_truncated_tree")
    inventory, directories = {}, {"": tree}
    children = defaultdict(list)
    for record in records:
        header, _, name = record.partition(b"\t")
        mode, kind, oid = header.decode("ascii").split(" ")
        path = name.decode("utf-8")
        if (_TYPES.get(mode) != kind or not _oid(oid) or path in inventory or path in directories
                or path.rpartition("/")[0] not in directories or len(path) > 1000 or "\\" in path
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in path)
                or any(part in {"", ".", "..", ".git"} for part in path.split("/"))):
            raise ValueError("snapshot_invalid_entry")
        # Reconstruct each directory, including empty trees. Inventory
        # commitments omit directories, but the shadow check must see them.
        parent, _, leaf = path.rpartition("/")
        leaf = leaf.encode()
        record = mode.lstrip("0").encode() + b" " + leaf + b"\0" + bytes.fromhex(oid)
        children[parent].append((leaf + (b"/" if kind == "tree" else b""), record))
        if kind == "tree":
            directories[path] = oid
        inventory[path] = mode, oid
    for path, oid in directories.items():
        _verify("tree", oid, b"".join(row for _, row in sorted(children[path])))
    return dict(sorted(inventory.items()))


def inventory_digest(inventory) -> str:
    return _digest([[p, *entry] for p, entry in sorted(inventory.items()) if entry[0] != "040000"])


def read_members(repo: Path, inventory, paths: set[str], *, max_bytes=None) -> Iterator[tuple[str, bytes]]:
    if not isinstance(paths, set) or not paths <= inventory.keys():
        raise ValueError("snapshot_invalid_selection")
    selected = sorted(paths)
    for path in selected:
        mode, oid = inventory[path]
        if mode not in _REGULAR or not _oid(oid):
            raise ValueError("snapshot_invalid_member")
    if not selected:
        return
    # Alternate one request and response to bound buffering and avoid pipe deadlocks.
    with subprocess.Popen(_command(repo, "cat-file", "--batch"), env=_ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as batch:
        for path in selected:
            oid = inventory[path][1]
            batch.stdin.write(oid.encode() + b"\n")
            batch.stdin.flush()
            header = batch.stdout.readline(80)
            match = re.fullmatch(oid.encode() + rb" blob ([0-9]+)\n", header)
            if not match:
                raise ValueError("snapshot_missing_blob")
            size = int(match[1])
            if max_bytes is not None and size > max_bytes:
                batch.kill()
                raise ValueError("snapshot_member_too_large")
            body = batch.stdout.read(size)
            if len(body) != size or batch.stdout.read(1) != b"\n":
                raise ValueError("snapshot_truncated_blob")
            _verify("blob", oid, body)
            yield path, body
        batch.stdin.close()
        if batch.stdout.read(1) or batch.wait():
            raise ValueError("snapshot_batch_failed")


# Reproduce the v4 membership boundary without importing the inspected tree.
_SKIP = {".git", ".venv", "venv", "node_modules", ".next", "dist", "build", "vendor",
         "coverage", "coverage_html", "__pycache__"}
_OTHER = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".java", ".go", ".rs", ".cs",
          ".rb", ".php", ".swift", ".kt", ".kts", ".mjs", ".cjs", ".mts", ".cts")
_INFRA = {"Dockerfile", "Procfile", "railway.toml", "fly.toml", "render.yaml", "vercel.json", "railway.json"}
_QT = "tests/fixtures/bitcoin_qt_translation/bitcoin_sq.ts"
_QT_OID = "4aa7611b9bdeb174607810572d0ac79720edad14"


def _group(path, mode, oid):
    name = PurePosixPath(path)
    if mode == "040000" or any(part.casefold() in _SKIP for part in name.parts):
        return None
    if mode not in _REGULAR or path.lower().endswith(_OTHER) or (path == _QT and oid == _QT_OID):
        return "unsupported"
    if (name.suffix.casefold() in {".py", ".js", ".jsx", ".ts", ".tsx"}
            and not path.casefold().endswith((".min.js", ".min.jsx"))):
        return "components"
    if name.name == "package.json":
        return "dependency_declarations"
    if name.name in _INFRA:
        return "declared_infrastructure"
    return None


def _locations(path, text, dynamic):
    # Reproduce the observer's raw observations, never perform import lookup.
    if path.lower().endswith(".py"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # Never print source lines in syntax warnings.
            tree = ast.parse(text)
        loaders = {"__import__", "import_module", "builtins.__import__", "importlib.import_module"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname and alias.name in ("importlib", "builtins"):
                        method = "import_module" if alias.name == "importlib" else "__import__"
                        loaders.add(alias.asname + "." + method)
                    yield node.lineno, alias.name
            elif isinstance(node, ast.ImportFrom):
                base = "." * node.level + (node.module or "")
                for alias in node.names:
                    if (base, alias.name) in {("importlib", "import_module"), ("builtins", "__import__")}:
                        loaders.add(alias.asname or alias.name)
                    yield node.lineno, base
        # Treat direct loading and simple aliases as a veto. The protected
        # observer can flag additional cases. Never evaluate call arguments.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if (isinstance(fn, ast.Name) and fn.id in loaders
                    or isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name)
                    and fn.value.id + "." + fn.attr in loaders):
                dynamic.append(node.lineno)
        return
    # v4 binds lexical JS/TS locations with an empty base. Preserve the
    # denominator and never expose the strings or propose these as external.
    masked = re.sub(r"/\*.*?\*/|//[^\n]*|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|\x60(?:\\.|[^\x60\\])*\x60|/(?![/*])(?:\\.|[^/\\\n])+/[dgimsuvy]*",
                    lambda m: " " * len(m.group()), text, flags=re.DOTALL)
    for match in re.finditer(r"""\b(?:import|export)\s+(?:[^;\n]*?\bfrom\s*)?["']([^"'\n]+)["']""", text):
        if masked.startswith(("import", "export"), match.start()):
            yield text.count("\n", 0, match.start()) + 1, ""


def _receipt(document, commit, tree):
    receipt = document["receipt"] if document.get("version") == _INPUT else document
    identity, facts = receipt["identity"], receipt["facts"]
    _require(set(receipt) == {"version", "identity", "status", "facts", "eligible", "observed",
                              "missing", "unsupported", "digest"}
             and receipt["version"] == _RECEIPT and receipt["status"] == "verified"
             and set(identity) == {"repository", "commit_sha", "tree_sha", "run_id", "customer_id",
                                   "project_id", "snapshot_id"}
             and all(isinstance(v, str) and v.strip() and len(v) <= 512 for v in identity.values())
             and identity["repository"].isascii() and identity["repository"].casefold() == _NICO.casefold()
             and (identity["commit_sha"], identity["tree_sha"]) == (commit, tree)
             and receipt["digest"] == _digest({k: v for k, v in receipt.items() if k != "digest"}),
             "invalid_receipt_identity_or_commitment")
    _require(set(facts["imports"]) == {"version", "sites_sha256", "inventory_sha256", "origin_sha256",
                                       "shadowed", "ambiguous", "dynamic"}
             and facts["imports"]["version"] == "nico.architecture-import-classification.v1"
             and facts["gaps"] == {} and receipt["missing"] == 0
             and _oid(facts["observation_sha256"], 64)
             and all(type(n) is int and n >= 0 for n in
                     (receipt["eligible"], receipt["observed"], receipt["missing"], receipt["unsupported"],
                      facts["components"], facts["dependency_declarations"], facts["declared_infrastructure"],
                      facts["interactions"]["import"])), "incomplete_receipt")
    return receipt


def _reproduce(repo, inventory, receipt):
    facts = receipt["facts"]
    binding = facts["imports"]
    _require(inventory_digest(inventory) == binding["inventory_sha256"], "full_inventory_mismatch")
    groups = {p: group for p, entry in inventory.items() if (group := _group(p, *entry))}
    selected = {p for p, group in groups.items() if group != "unsupported"}
    counts = Counter(groups.values())
    _require(len(selected) == receipt["eligible"] == receipt["observed"] and facts["components"] > 0
             and counts["unsupported"] == receipt["unsupported"]
             and all(counts[k] == facts[k] for k in ("components", "dependency_declarations", "declared_infrastructure"))
             and facts["qt_xml_excluded"] is (inventory.get(_QT, (None, None))[1] == _QT_OID)
             and facts["supplement"].keys() <= selected, "population_mismatch")
    modules, manifests, hashes, sites = {}, {}, {}, []
    dynamic = binding["dynamic"]
    for path, body in read_members(repo, inventory, selected):
        digest = hashes[path] = hashlib.sha256(body).hexdigest()
        text = body.decode("utf-8")
        _require("\0" not in text and not text.lstrip("\ufeff \t\r\n").startswith(
            ("version https://git-lfs.github.com/", "version https://hawser.github.com/",
             "version https://git-media.github.com/")), "unsupported_member")
        locations = Counter()
        if groups[path] == "components":
            modules[path] = digest
            detected = []
            locations.update(_locations(path, text, detected))
            _require(Counter(detected) <= Counter(dynamic.get(path, [])), "uncommitted_dynamic_site")
            sites.extend([path, line, base, n] for (line, base), n in sorted(locations.items()))
        elif groups[path] == "dependency_declarations":
            manifests[path] = digest
        if path in dynamic:
            lines = dynamic[path]
            limit = len(text.splitlines())
            _require(path.lower().endswith(".py") and lines and lines == sorted(lines)
                     and all(type(n) is int and 1 <= n <= limit for n in lines),
                     "invalid_dynamic_locations")
        if path in facts["supplement"]:
            row = facts["supplement"][path]
            _require(row["sha256"] == digest and row["blob_sha"] == inventory[path][1]
                     and row["bytes"] == len(body) and row["lines"] == len(text.splitlines())
                     and row.get("dynamic_import_lines") == dynamic.get(path)
                     and Counter((n, name) for kind, n, name in row["sites"] if kind == "import") == locations,
                     "supplement_mismatch")
    scope = [[path, inventory[path][1], group] + ([hashes[path]] if path in hashes else [])
             for path, group in sorted(groups.items())]
    _require(dynamic.keys() <= modules.keys() and _digest(scope) == facts["scope_sha256"]
             and _digest({**modules, **manifests}) == facts["members_sha256"], "member_scope_mismatch")
    _require(_digest(sites) == binding["sites_sha256"]
             and sum(s[3] for s in sites) == facts["interactions"]["import"], "site_population_mismatch")
    return modules, manifests, sites


def _protected_targets(document, modules, manifests, sites):
    """Only the independently pinned v2 projection can supply internal edges."""
    if document["version"] == _RECEIPT:
        return {}
    nodes, rows = document["source_modules"], document["import_classifications"]
    _require(document["runtime_verified"] is False and document["ownership_verified"] is False
             and document["package_manifests"] == manifests
             and {p: row["sha256"] for p, row in nodes.items()} == modules
             and isinstance(rows, list) and len(rows) == len(sites), "projection_population_mismatch")
    internal, edges, unknown = {}, Counter(), Counter()
    for row, site in zip(rows, sites):
        path, line, base, count = site
        _require(_encode([row[k] for k in ("source", "line", "base", "observations")]) == _encode(site),
                 "projection_site_mismatch")
        status, target = row["classification"], row["target"]
        if status == "verified_internal":
            _require(path.lower().endswith(".py") and target in modules and target.endswith(".py")
                     and row["external_evidence"] is None, "invalid_internal_target")
            internal[path, line, base] = target
            edges[path, target, line] += count
        else:
            _require(target is None and status in ("verified_external", "unresolved"), "invalid_site_status")
            if status == "unresolved":
                unknown[path] += count
    expected = [{"source": p, "target": t, "line": n, "observations": count}
                for (p, t, n), count in sorted(edges.items())]
    _require(_encode(document["python_import_base_matches"]) == _encode(expected)
             and all(type(node["unresolved_imports"]) is int and node["unresolved_imports"] == unknown[p]
                     for p, node in nodes.items()), "projection_edge_mismatch")
    return internal


def _fold(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _reference(packet, scope, inventory):
    """Check the separately authenticated static search plan and module manifest."""
    if packet is None:
        return None, {}
    _require(set(packet) == {"version", "scope", "search", "modules"} and packet["version"] == _REFERENCE
             and packet["scope"] == scope, "reference_scope_mismatch")
    search = packet["search"]
    _require(set(search) == {"scope_sha256", "roots", "complete", "no_unmodeled_overrides", "search_plan_sha256"}
             and search["scope_sha256"] == _digest(scope) and search["complete"] is True
             and search["no_unmodeled_overrides"] is True and _oid(search["search_plan_sha256"], 64),
             "unverified_search_plan")
    roots = search["roots"]
    _require(isinstance(roots, list) and roots and all(
        root == "." or (root in inventory and inventory[root][0] == "040000") for root in roots)
        and len({_fold(p) for p in roots}) == len(roots), "invalid_or_duplicate_roots")
    modules = {}
    _require(isinstance(packet["modules"], list), "invalid_reference_manifest")
    for origin in packet["modules"]:
        base = origin["base"]
        _require(set(origin) == {"scope_sha256", "base", "provider", "artifact_sha256", "member", "member_sha256"}
                 and origin["scope_sha256"] == search["scope_sha256"]
                 and origin["provider"] in ("standard_library", "third_party")
                 and _oid(origin["artifact_sha256"], 64) and _oid(origin["member_sha256"], 64)
                 and isinstance(origin["member"], str) and origin["member"]
                 and all(part.isidentifier() for part in base.split("."))
                 and _fold(base) not in modules, "invalid_or_ambiguous_module_origin")
        modules[_fold(base)] = origin
    return search, modules


def _owners(inventory, roots):
    # Check the complete inventory, *including* ignored directories, links,
    # submodules, extension modules and possible implicit namespace packages.
    owners = defaultdict(set)
    declared = {_fold(r): r for r in roots}
    found = set()
    for path in inventory:
        parent, _, leaf = path.rpartition("/")
        root = declared.get(_fold(parent or "."))
        if root is None:
            continue
        _require(root == (parent or "."), "ambiguous_root_spelling")
        found.add(root)
        owners[_fold(leaf).split(".", 1)[0]].add(path)
    _require(found == set(roots), "empty_or_missing_root")
    return {name: sorted(values) for name, values in owners.items()}


def _source_origin(base, origins):
    """Dotted names need explicit parent packages from the same artifact."""
    entry = origins.get(_fold(base))
    if not entry or entry["base"] != base:
        return None
    # The NICO reference request for hashlib specifically requires the
    # module member. A same-named package cannot satisfy that request.
    if base == _FOCUS[2] and entry["member"] != "hashlib.py":
        return None
    parts = base.split(".")
    for i in range(1, len(parts) + 1):
        prefix = ".".join(parts[:i])
        item = origins.get(_fold(prefix))
        stem = prefix.replace(".", "/")
        if (not item or item["base"] != prefix or item["artifact_sha256"] != entry["artifact_sha256"]
                or item["provider"] != entry["provider"]
                or not (item["member"] == stem + "/__init__.py"
                        or (i == len(parts) and item["member"] == stem + ".py"))):
            return None
    return entry


def _kept_target(path, base, target, roots, parents):
    # Preserve a witnessed edge only when its spelling still agrees with
    # the proposed roots. Never manufacture an internal edge here.
    if not roots:
        return True
    suffix = base.lstrip(".")
    if not suffix:
        return False
    if base.startswith("."):
        level = len(base) - len(suffix)
        prefix = "" if parents == ["."] else parents[0] + "/"
        parts = path.removeprefix(prefix).split("/")
        if level >= len(parts):
            return False
        prefixes = [prefix + "/".join(parts[:-level]) + "/"]
    else:
        prefixes = ["" if r == "." else r + "/" for r in roots]
    return any(target == prefix + suffix.replace(".", "/") + ending
               for prefix in prefixes for ending in (".py", "/__init__.py"))


def _review(scope, search, origins, inventory, sites, internal, dynamic, reference_pin):
    roots = search["roots"] if search else []
    owners = _owners(inventory, roots)
    root_pin = _digest(search) if search else None
    rows, claims, totals = [], [], dict.fromkeys(("verified_internal", "verified_external", "unresolved"), 0)
    for site in sites:
        path, line, base, count = site
        key = path, line, base
        parents = [r for r in roots if r == "." or path.startswith(r + "/")]
        matches = owners.get(_fold(base.split(".")[0]), []) if search and base and not base.startswith(".") else None
        origin = _source_origin(base, origins)
        row = {"site": site, "classification": "unresolved", "protected_target": internal.get(key),
               "local_candidates": matches, "origin_sha256": None, "clearance_sha256": None}
        if not path.lower().endswith(".py"):
            reason = "non_python_lexical_observation"
        elif search and not parents:
            reason = "outside_declared_roots"
        elif search and ((matches and len(matches) > 1) or len(parents) != 1):
            reason = "ambiguous_roots"
        elif key in internal:
            target = internal[key]
            if not _kept_target(path, base, target, roots, parents):
                reason = "target_changed_under_declared_roots"
            else:
                row["classification"] = "verified_internal"
                reason = "protected_internal_match"
        elif base.startswith("."):
            reason = "unproven_relative_base"
        elif not search:
            reason = "authenticated_search_plan_missing"
        elif matches:
            reason = "possible_local_shadow"
        elif path in dynamic:
            reason = "dynamic_import_in_source"
        elif origin is None:
            reason = ("unsupported_or_namespace_origin" if _fold(base) in origins
                      else "authenticated_module_origin_missing")
        else:
            # Derive the site from Git and the committed population. No
            # reference may dictate an observed line, alias count or verdict.
            origin_pin = _digest(origin)
            clearance = {"scope_sha256": search["scope_sha256"], "reference_sha256": reference_pin,
                         "roots_evidence_sha256": root_pin,
                         "origin_sha256": origin_pin, "site": site, "local_candidates": matches}
            pin = _digest(clearance)
            _require(pin != origin_pin and matches == [], "missing_shadow_clearance")
            claims.append([*site, origin_pin, pin])
            row.update(classification="verified_external", origin_sha256=origin_pin,
                       clearance_sha256=pin, clearance=clearance)
            reason = "authenticated_reference_and_local_clearance"
        row["reason"] = reason
        totals[row["classification"]] += count
        rows.append(row)
    candidate = None
    if search:
        candidate = {key: scope[key] for key in ("repository", "commit_sha", "tree_sha",
                                                  "members_sha256", "inventory_sha256")}
        candidate.update(version=_ORIGINS, roots=roots, roots_evidence_sha256=root_pin, external_sites=claims)
    return candidate, {"scope": scope, "scope_sha256": _digest(scope), "search": search,
                       "reference_records": {_digest(v): v for v in origins.values()},
                       "roots_evidence_sha256": root_pin, "sites": rows, "counts": totals,
                       "dynamic_sites_unresolved": dynamic,
                       "focus": next((row for row in rows if tuple(row["site"][:3]) == _FOCUS), None)}


def produce(args):
    repo = args.repo.resolve(strict=True)
    _require(not args.out.resolve().is_relative_to(repo), "private_output_required")
    _require(bool(args.reference) == (args.reference_sha256 is not None), "reference_and_pin_required_together")
    evidence = _pinned(args.evidence, args.evidence_sha256, repo)
    receipt = _receipt(evidence, args.commit, args.tree)
    inventory = read_inventory(repo, args.commit, args.tree)
    modules, manifests, sites = _reproduce(repo, inventory, receipt)
    targets = _protected_targets(evidence, modules, manifests, sites)
    facts, binding = receipt["facts"], receipt["facts"]["imports"]
    scope = {"repository": receipt["identity"]["repository"], "commit_sha": args.commit, "tree_sha": args.tree,
             "inventory_sha256": binding["inventory_sha256"], "members_sha256": facts["members_sha256"],
             "sites_sha256": binding["sites_sha256"], "receipt_sha256": receipt["digest"]}
    packet = _pinned(args.reference, args.reference_sha256, repo) if args.reference else None
    search, origins = _reference(packet, scope, inventory)
    candidate, report = _review(scope, search, origins, inventory, sites, targets, binding["dynamic"],
                                args.reference_sha256)
    _require(sum(report["counts"].values()) == facts["interactions"]["import"], "unreconciled_observations")
    report.update(version="nico.architecture-origin-review.v1", status="review_only" if search else "missing_reference",
                  evidence_sha256=args.evidence_sha256, reference_sha256=args.reference_sha256,
                  candidate_sha256=_digest(candidate) if candidate else None,
                  static_observations=facts["interactions"]["import"], input_version=evidence["version"],
                  modules_without_static_sites=sorted(modules.keys() - {site[0] for site in sites}))
    args.out.mkdir(mode=0o700, exist_ok=False)
    with (args.out / "review.json").open("xb") as file:
        file.write(_encode(report))
    if candidate:
        with (args.out / "candidate.json").open("xb") as file:
            file.write(_encode(candidate))
    else:
        # A request with an empty search declaration cannot be accepted
        # as evidence. Keep the authority's decisions and hashes unset.
        request = {"version": _REFERENCE, "scope": scope, "modules": [],
                   "search": {"scope_sha256": _digest(scope), "roots": None, "complete": None,
                              "no_unmodeled_overrides": None, "search_plan_sha256": None}}
        with (args.out / "reference-request.json").open("xb") as file:
            file.write(_encode(request))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "evidence", "reference", "out"):
        parser.add_argument("--" + name, type=Path, required=name != "reference")
    for name in ("commit", "tree", "evidence-sha256", "reference-sha256"):
        parser.add_argument("--" + name, required=name != "reference-sha256")
    args = parser.parse_args()
    try:
        produce(args)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, SyntaxError, RecursionError, OverflowError) as exc:
        # Never echo private paths, reference data or source text.
        reason = str(exc) if type(exc) is ValueError and re.fullmatch("[a-z_]+", str(exc)) else "invalid_private_input"
        parser.error(reason)


if __name__ == "__main__":
    main()
