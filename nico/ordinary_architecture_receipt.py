"""Bounded static source facts. Integrity and origin come from the protected record."""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import re
import unicodedata

from nico.canonical_complexity_union_v1 import _QT_XML_OID
from nico.exact_source_python_measurement_v1 import QT_REFERENCE, _path
from nico.full_assessment_complexity_evidence import CPP_SOURCE_SUFFIXES
from nico.full_source_archive_profile_v1 import SKIP_PARTS, _eligible
from nico.node_scanner_applicability_v1 import is_supported_qt_translation_bytes
from nico.snapshot_execution_inputs import matches_tree, raw_input_record
from nico.source_architecture_evidence_v1 import verified_observation

_LEGACY = "nico.ordinary-architecture-receipt.v1"
_PRIMARY = "nico.ordinary-architecture-receipt.v2"
SUPPLEMENTED = "nico.ordinary-architecture-receipt.v3"
VERSION = "nico.ordinary-architecture-receipt.v4"
PREVIOUS_INPUT = "nico.architecture-evaluator-input.v1"
EVALUATOR_INPUT = "nico.architecture-evaluator-input.v2"
IMPORTS = "nico.architecture-import-classification.v1"
ORIGINS = "nico.architecture-static-origins.v1"

_ID = {"run_id", "repository", "customer_id", "project_id", "snapshot_id", "commit_sha", "tree_sha"}
_MANIFESTS = {"Dockerfile", "Procfile", "railway.toml", "fly.toml", "render.yaml", "vercel.json", "railway.json"}
_OTHER_SOURCE = (*CPP_SOURCE_SUFFIXES, ".java", ".go", ".rs", ".cs", ".rb", ".php", ".swift",
                 ".kt", ".kts", ".mjs", ".cjs", ".mts", ".cts")
_KINDS = {"import", "http_call", "storage_call", "process_call", "route_declaration"}
_GROUPS = ("components", "declared_infrastructure", "dependency_declarations")
_COUNTS = ("eligible", "observed", "missing", "unsupported")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _identity_ok(identity: dict) -> bool:
    return (isinstance(identity, dict) and set(identity) == _ID
            and all(isinstance(value, str) and value.strip() and len(value) <= 512 for value in identity.values())
            and all(re.fullmatch("[0-9a-f]{40}", identity[key]) and identity[key].strip("0") for key in ("commit_sha", "tree_sha")))


def is_architecture_manifest(path: str) -> bool:
    """Select supported declaration names, never generated or vendored paths."""
    parts = path.split("/")
    return (parts[-1] in _MANIFESTS | {"package.json"}
            and not any(part.casefold() in SKIP_PARTS for part in parts))


def _group(path: str, entry: dict) -> str | None:
    """Count regular first-party inputs supported by the static observer."""
    parts = path.split("/")
    if any(part.casefold() in SKIP_PARTS for part in parts):
        return None
    if (entry["mode"] in ("120000", "160000") or path.lower().endswith(_OTHER_SOURCE)
            or (path == QT_REFERENCE and entry.get("sha") == _QT_XML_OID)):
        # The exact pinned Qt XML fixture remains explicit outside the
        # supported source population. A .ts suffix alone cannot credit it.
        return "unsupported"
    if _eligible(path):
        return "components"
    if parts[-1] in _MANIFESTS:
        return "declared_infrastructure"
    if parts[-1] == "package.json":
        return "dependency_declarations"
    return None


_GAPS = {"not_acquired", "read_failed", "size_limit", "unverified_blob", "unsupported_text", "parse_failed"}


def overflow_paths(inventory: dict, selected: set[str]):
    """Only unselected regular inputs. Never retry a primary failure."""
    from nico.full_source_archive_profile_v1 import MAX_SOURCE_FILE_BYTES
    from nico.hosted_assessment import MAX_FILE_BYTES

    manifests, sources = [], []
    for path, entry in inventory.items():
        if (path in selected or not _path(path) or entry["type"] != "blob"
                or entry["mode"] not in ("100644", "100755")):
            continue
        group = _group(path, entry)
        if group in _GROUPS:
            source = group == "components"
            if entry["size"] <= (MAX_SOURCE_FILE_BYTES if source else MAX_FILE_BYTES):
                (sources if source else manifests).append(path)
    return sorted(manifests) + sorted(sources)


def _verified_source(identity, observation):
    evidence = {**identity, "snapshot_commit_sha": identity["commit_sha"], "snapshot_tree_sha": identity["tree_sha"],
                "architecture_evidence": {"source_observation": observation}}
    context = {**identity, "prior_stage_results": {"immutable_repository_snapshot": {"snapshot": identity}}}
    return verified_observation(evidence, context)


def _unsupported(text):
    return "\0" in text or text.lstrip("\ufeff \t\r\n").startswith((
        "version https://git-lfs.github.com/", "version https://hawser.github.com/",
        "version https://git-media.github.com/",
    ))


class ArchitectureOverflow:
    """Stage-local receiver. Keep only checked facts, never files or source text."""

    def __init__(self, identity, live):
        self.identity = dict(identity)
        self.live = live
        self.rows = {}
        self.failures = {}

    def __reduce_ex__(self, protocol):
        raise TypeError("architecture_capture_not_serializable")

    def observe(self, inventory, bodies, failed):
        from nico.source_architecture_evidence_v1 import analyze_source_architecture

        self.failures.update(dict.fromkeys(failed, "read_failed"))
        for path, body in bodies.items():
            if not self.live():
                return
            entry = inventory[path]
            record = raw_input_record(body)
            if not matches_tree(record, entry):
                self.failures[path] = "unverified_blob"
                continue
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError:
                self.failures[path] = "unsupported_text"
                continue
            if _unsupported(text):
                self.failures[path] = "unsupported_text"
                continue
            # Isolate parser failures. Only structural evidence and import
            # bases are needed for projection, never manifest or JS literals.
            try:
                observation = analyze_source_architecture(
                    {path: text}, **{k: self.identity[k] for k in ("run_id", "repository", "commit_sha", "snapshot_id")}
                )
                source = _verified_source(self.identity, observation)
                group = _group(path, entry)
                if (source is None or group not in _GROUPS or len(source[group]) != 1
                        or source[group][0]["path"] != path or source["parser_notes"]
                        or source["input_inventory"] != [{"path": path, "observed_text_sha256": record["sha256"],
                            "observed_text_bytes": len(body), "observed_line_count": len(text.splitlines())}]):
                    raise ValueError("unverified_architecture_observation")
                sites = [[row["kind"], row["evidence"]["line"],
                          row["target"] if row["kind"] == "import" and path.lower().endswith(".py") else ""]
                         for row in source["interactions"]]
                self.rows[path] = {**record, "lines": len(text.splitlines()), "sites": sites}
                if group == "components" and source[group][0].get("dynamic_import_lines"):
                    self.rows[path]["dynamic_import_lines"] = source[group][0]["dynamic_import_lines"]
            except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
                self.failures[path] = "parse_failed"


def _valid_supplement(rows, *, current=True):
    from nico.anonymous_git_overflow_v1 import _MAX_BYTES, _MAX_FILES, _FRAME

    if not isinstance(rows, dict) or len(rows) > _MAX_FILES:
        return False
    optional = {"dynamic_import_lines"} if current else set()
    total = 0
    for path, row in rows.items():
        if (not _path(path) or not isinstance(row, dict)
                or set(row) - optional != {"sha256", "blob_sha", "bytes", "lines", "sites"}
                or any(type(row[k]) is not int or row[k] < 0 for k in ("bytes", "lines"))
                or row["lines"] > row["bytes"] or not isinstance(row["sites"], list)
                or any(not isinstance(row[k], str) or not re.fullmatch(pattern, row[k]) or not row[k].strip("0")
                       for k, pattern in (("sha256", "[0-9a-f]{64}"), ("blob_sha", "[0-9a-f]{40}")))):
            return False
        total += row["bytes"] + _FRAME
        group = _group(path, {"mode": "100644", "sha": row["blob_sha"]})
        if group not in _GROUPS or (group != "components" and row["sites"]):
            return False
        if "dynamic_import_lines" in row:
            lines = row["dynamic_import_lines"]
            if (not path.lower().endswith(".py") or not isinstance(lines, list) or not lines
                    or any(type(n) is not int or not 1 <= n <= row["lines"] for n in lines)
                    or lines != sorted(lines)):
                return False
        for site in row["sites"]:
            if not isinstance(site, list) or len(site) != 3:
                return False
            kind, line, name = site
            if (not isinstance(kind, str) or kind not in _KINDS or type(line) is not int
                    or not 1 <= line <= row["lines"] or not isinstance(name, str)):
                return False
            if kind == "import" and path.lower().endswith(".py"):
                suffix = name.lstrip(".")
                if not name or (suffix and not all(part.isidentifier() for part in suffix.split("."))):
                    return False
            elif name:
                return False
    return total <= _MAX_BYTES


def _join(source, rows):
    """Reconstruct just the fields used by the static evaluator on a private copy."""
    if rows.keys() & {row["path"] for row in source["input_inventory"]}:
        raise ValueError("duplicate_architecture_input")
    for path, row in rows.items():
        group = _group(path, {"mode": "100644"})
        source[group].append({"path": path, "evidence": {"observed_text_sha256": row["sha256"]},
                              "language": "python" if path.lower().endswith(".py") else "javascript-typescript"})
        if "dynamic_import_lines" in row:
            source[group][-1]["dynamic_import_lines"] = row["dynamic_import_lines"]
        source["interactions"].extend({"source": path, "kind": kind, "target": name, "evidence": {"line": line}}
                                      for kind, line, name in row["sites"])


def _python_import_base(source: str, name: str, modules: set[str], *, declared=False) -> str | None:
    """Match only an explicit source package, never a runtime search path.

    The observer retains the base of a from-import, not its imported symbols.
    Bare relative bases, implicit namespace packages and ambiguous paths stay unknown.
    """
    suffix = name.lstrip(".")
    if not suffix or not all(part.isidentifier() for part in suffix.split(".")):
        return None
    level = len(name) - len(suffix)
    if level:
        parents = source.split("/")[:-1]
        if level > len(parents):
            return None
        # Each traversed package, including the importer's, must be explicit.
        root = "/".join(parents)
        for index in range(level):
            if index:
                root = root.rpartition("/")[0]
            if root + "/__init__.py" not in modules or root + ".py" in modules:
                return None
        base = root + "/" + suffix.replace(".", "/")
    else:
        # The caller supplies paths relative to one root. Never guess a
        # src/ layout, environment path or third-party installation.
        base = suffix.replace(".", "/")
    file, package = base + ".py", base + "/__init__.py"
    if (file in modules) == (package in modules):
        return None
    if not declared and not level and "/" not in base and file in modules:
        return None  # A bare module name has no explicit package boundary.
    parent = base.rpartition("/")[0]
    while parent:
        if parent + "/__init__.py" not in modules or parent + ".py" in modules:
            return None
        parent = parent.rpartition("/")[0]
    return file if file in modules else package


def _sha256(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value) and value.strip("0"))


def _import_sites(source, components):
    # Keep each base on a multi-import line distinct. Aliases of the same
    # base share a site, but every observation still counts. Never copy JS
    # import strings into the projection.
    counts = Counter((row["source"], row["evidence"]["line"],
                      row["target"] if row["source"].lower().endswith(".py") else "")
                     for row in source["interactions"]
                     if row["kind"] == "import" and row["source"] in components)
    return [[*key, count] for key, count in sorted(counts.items())]


def _dynamic_sites(source, components):
    return {row["path"]: row["dynamic_import_lines"] for row in source["components"]
            if row["path"] in components and row.get("dynamic_import_lines")}


def _origin_scope(identity, members, inventory):
    """Only an independently pinned, complete static scope may clear a site."""
    from nico.ordinary_architecture_approval import _TRUSTED_ORIGINS

    fields = ("repository", "commit_sha", "tree_sha")
    key = tuple(identity[k] for k in fields)
    try:
        pin, raw = _TRUSTED_ORIGINS[key]
        if type(raw) is not bytes or hashlib.sha256(raw).hexdigest() != pin:
            return None
        doc = json.loads(raw)
        if (json.dumps(doc, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() != raw
                or set(doc) != {*fields, "version", "members_sha256", "inventory_sha256",
                                "roots", "roots_evidence_sha256", "external_sites"}
                or doc["version"] != ORIGINS or any(doc[k] != identity[k] for k in fields)
                or doc["members_sha256"] != members or doc["inventory_sha256"] != inventory
                or not _sha256(doc["roots_evidence_sha256"])):
            return None
        roots = doc["roots"]
        if (not isinstance(roots, list) or not roots or len(set(roots)) != len(roots)
                or any(root != "." and not _path(root) for root in roots)
                or not isinstance(doc["external_sites"], list)):
            return None
        origins = {}
        for row in doc["external_sites"]:
            path, line, name, count, origin, clearance = row
            if (not isinstance(row, list) or not _path(path) or not path.lower().endswith(".py")
                    or type(line) is not int or line < 1 or type(count) is not int or count < 1
                    or not isinstance(name, str) or not all(p.isidentifier() for p in name.split("."))
                    or not _sha256(origin) or not _sha256(clearance) or origin == clearance
                    or (path, line, name) in origins):
                return None
            origins[path, line, name] = (count, origin, clearance)
        return pin, roots, origins
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        return None


def _fold(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _root_index(roots, paths):
    """Conservative local names across all roots, including non-source files.

    A directory alone can be a namespace. Include links, skipped paths,
    extensions, bytecode and case/Unicode variants. No interpreter lookup.
    """
    prefixes = {_fold(root): root for root in roots}
    if len(prefixes) != len(roots):
        return None
    depths = sorted({0 if root == "." else root.count("/") + 1 for root in roots})
    found, owners = set(), defaultdict(set)
    for path in paths:
        if not _path(path):
            return None
        parts = path.split("/")
        for i in depths:
            if i >= len(parts):
                break
            prefix = "/".join(parts[:i]) if i else "."
            root = prefixes.get(_fold(prefix))
            if root is None:
                continue
            if prefix != root:
                return None
            found.add(root)
            # Keep distinct candidates even within one root (e.g. a
            # same-name extension and package, or case-fold collisions).
            owners[_fold(parts[i]).split(".", 1)[0]].add((root, parts[i]))
    return owners if found == set(roots) else None


def _origins_match_sites(origins, sites):
    observed = {(path, line, name): count for path, line, name, count in sites}
    return all(observed.get(site) == proof[0] for site, proof in origins.items())


def _import_binding(identity, facts, sites, paths, inventory):
    # Hash the whole non-tree population before eligibility filtering. The
    # protected receipt covers the resulting binding, never raw file bodies.
    digest = _digest([[p, inventory[p]["mode"], inventory[p]["sha"]] for p in sorted(paths)])
    binding = {"version": IMPORTS, "sites_sha256": _digest(sites), "inventory_sha256": digest,
               "origin_sha256": None, "shadowed": [], "ambiguous": []}
    scope = _origin_scope(identity, facts["members_sha256"], digest)
    if scope is None or facts["gaps"]:
        return binding
    pin, roots, origins = scope
    if not _origins_match_sites(origins, sites):
        return binding
    owners = _root_index(roots, inventory)
    if owners is None or any(root in inventory and inventory[root]["type"] != "tree" for root in roots):
        return binding
    # Only retain conflicts for observed absolute names. A local candidate
    # always vetoes external credit, even when it was excluded from parsing.
    external = {_fold(name.split(".")[0]) for _, _, name in origins}
    names = {_fold(name.split(".")[0]) for _, _, name, _ in sites if name and not name.startswith(".")}
    binding.update(origin_sha256=pin, ambiguous=sorted(name for name in names if len(owners[name]) > 1),
                   shadowed=sorted(name for name in names & external if owners[name]))
    return binding


def _import_projection(identity, facts, python, sites):
    """Derive classifications from actual sites, never from submitted verdicts."""
    binding = facts["imports"]
    if binding["sites_sha256"] != _digest(sites):
        raise ValueError("architecture_import_sites_changed")
    pin = binding["origin_sha256"]
    # With no attestation, preserve only the old positive evidence of
    # explicit tree-local package chains. No bare file or external credit.
    roots, origins = ["."], {}
    if pin is not None:
        scope = _origin_scope(identity, facts["members_sha256"], binding["inventory_sha256"])
        if scope is None or scope[0] != pin:
            raise ValueError("architecture_origin_scope_changed")
        _, roots, origins = scope
        if not _origins_match_sites(origins, sites):
            raise ValueError("architecture_origin_sites_changed")
    ambiguous = set(binding["ambiguous"])
    shadowed = set(binding["shadowed"])
    by_root = {}
    for root in roots:
        prefix = "" if root == "." else root + "/"
        by_root[prefix] = {path[len(prefix):] for path in python if path.startswith(prefix)}
        # Cross-check even an offline export against all observed modules.
        shadowed.update(_fold(path.split("/", 1)[0].split(".", 1)[0]) for path in by_root[prefix])
    rows, matches, unknown = [], Counter(), Counter()
    for path, line, name, count in sites:
        target = proof = None
        reason = "language_outside_python_graph"
        if path in python:
            top = _fold(name.split(".")[0])
            # Match the producer's scope check even for absolute imports.
            # A pin cannot disambiguate a source under two declared roots.
            parents = [prefix for prefix in by_root if path.startswith(prefix)]
            if not parents:
                reason = "source_outside_declared_roots"
            elif len(parents) != 1:
                reason = "ambiguous_roots"
            elif name.startswith("."):
                # A relative base must stay within a single known package
                # chain. Do not traverse above its declared import root.
                prefix = parents[0]
                match = _python_import_base(path[len(prefix):], name, by_root[prefix])
                if match:
                    target = prefix + match
                reason = "unproven_relative_base"
            elif top in ambiguous:
                reason = "ambiguous_root"
            else:
                candidates = [prefix + match for prefix, modules in by_root.items()
                              if (match := _python_import_base(path, name, modules, declared=pin is not None))]
                reason = "unverified_origin" if pin else "no_verified_import_scope"
                if len(candidates) == 1:
                    target = candidates[0]
                elif top in shadowed:
                    reason = "possible_local_shadow"
                elif pin is not None and path in binding["dynamic"]:
                    # Keep witnessed internal edges above, but never clear
                    # uncertainty with a static origin in a dynamic source.
                    reason = "dynamic_import_in_source"
                elif not candidates:
                    claim = origins.get((path, line, name))
                    if claim and claim[0] == count:
                        proof = {"origin_sha256": claim[1], "clearance_sha256": claim[2]}
        if target:
            status = "verified_internal"
            matches[path, target, line] += count
        elif proof:
            status = "verified_external"
        else:
            status = "unresolved"
            unknown[path] += count
        rows.append({"source": path, "line": line, "base": name, "observations": count,
                     "classification": status, "target": target, "external_evidence": proof,
                     "reason": reason if status == "unresolved" else None})
    return rows, matches, unknown


def _receipt(identity: dict, facts: dict, eligible: int = 0, unsupported: int = 0, *, version=VERSION) -> dict:
    observed = sum(facts.get(group, 0) for group in _GROUPS)
    missing = eligible - observed
    status = "unavailable"
    if facts:
        status = "incomplete" if missing else "verified" if observed else "empty"
    payload = dict(version=version, identity=dict(identity), status=status, facts=facts,
                   eligible=eligible, observed=observed, missing=missing, unsupported=unsupported)
    return {**payload, "digest": _digest(payload)}


def _collect(identity: dict, profile: dict, observation: dict, overflow) -> dict:
    if (profile["tree_sha"] != identity["tree_sha"] or profile["inventory_complete"] is not True
            or profile["tree_collection_succeeded"] is not True or profile["tree_truncated"] is not False):
        return _receipt(identity, {})
    paths = profile["tree_paths"]
    inventory = profile["raw_blob_inventory"]
    files = profile["files"]
    raw = profile["raw_input_records"]
    if (not isinstance(paths, list) or not isinstance(inventory, dict)
            or not isinstance(files, dict) or not isinstance(raw, dict)
            or len(paths) != len(set(paths))
            or set(paths) != {p for p, row in inventory.items() if row["type"] != "tree"}
            or not files.keys() <= set(paths) or not raw.keys() <= files.keys()):
        return _receipt(identity, {})

    # Reuse the observer's version, digest, evidence-line and snapshot checks.
    source = _verified_source(identity, observation)
    if source is None:
        return _receipt(identity, {})
    inputs = {row["path"]: row for row in source["input_inventory"]}
    if inputs.keys() != files.keys():
        return _receipt(identity, {})
    rows, failures = {}, {}
    if (type(overflow) is ArchitectureOverflow and overflow.identity == identity and overflow.live()
            and overflow.rows.keys() <= inventory.keys() and _valid_supplement(overflow.rows)):
        rows, failures = overflow.rows, overflow.failures
        _join(source, rows)
    groups = {}
    for group in _GROUPS:
        for row in source[group]:
            path = row["path"]
            if path in groups:
                return _receipt(identity, {})
            groups[path] = group

    excluded = set(profile["symlink_paths_not_followed"])
    for key in ("submodule_entries", "lfs_pointer_entries"):
        excluded.update(item["path"] for item in profile[key])
    facts = dict.fromkeys(_GROUPS, 0)
    components = set()
    qt_translations = set()
    verified_members = {}
    scope = []
    gaps = {}
    selected = set(profile.get("raw_input_selected_paths", ()))
    oversized = set(profile.get("size_excluded_paths", ()))
    eligible = unsupported = 0
    for path in sorted(paths):
        entry = inventory[path]
        if (not isinstance(path, str) or "\0" in path or any(p in ("", ".", "..") for p in path.split("/"))
                or entry.get("path", path) != path or not re.fullmatch("[0-9a-f]{40}", entry["sha"])
                or not entry["sha"].strip("0")
                or (entry["type"], entry["mode"]) not in {
                    ("blob", "100644"), ("blob", "100755"), ("blob", "120000"), ("commit", "160000")}):
            return _receipt(identity, {})
        group = _group(path, entry)
        if group is None:
            continue
        if group == "unsupported":
            unsupported += 1
            scope.append((path, entry["sha"], group))
            continue
        eligible += 1
        # The original bytes must match both the tree and the observed text.
        failure = failures.get(path, "not_acquired")
        record = None
        if path in excluded:
            failure = "unsupported_text"
        elif path in rows:
            if path in selected or not matches_tree(rows[path], entry):
                return _receipt(identity, {})
            record = rows[path]
        elif path in files:
            text = files[path]
            original = raw.get(path)
            item = inputs[path]
            candidate = raw_input_record(text.encode("utf-8"))
            if _unsupported(text):
                failure = "unsupported_text"
            elif (not isinstance(original, dict) or type(original.get("bytes")) is not int
                    or original != candidate or not matches_tree(candidate, entry)
                    or item["observed_text_sha256"] != candidate["sha256"]
                    or item["observed_text_bytes"] != candidate["bytes"]
                    or item["observed_line_count"] != len(text.splitlines())):
                failure = "unverified_blob"
            elif (group == "components" and path.lower().endswith(".ts")
                  and "<TS" in text and is_supported_qt_translation_bytes(text.encode("utf-8"))):
                # Qt is unsupported only when its exact, verified blob proves it.
                if path in groups:
                    return _receipt(identity, {})
                qt_translations.add(path)
                eligible -= 1
                unsupported += 1
                scope.append((path, entry["sha"], "qt_translation_xml.v1", candidate["sha256"]))
                continue
            elif groups.get(path) != group:
                failure = "parse_failed"
            else:
                record = candidate
        elif path in selected:
            failure = "read_failed"
        elif path in oversized:
            failure = "size_limit"
        if record is None:
            gaps[failure] = gaps.get(failure, 0) + 1
            scope.append((path, entry["sha"], failure))
            continue
        facts[group] += 1
        if group == "components":
            components.add(path)
        if group in ("components", "dependency_declarations"):
            verified_members[path] = record["sha256"]
        scope.append((path, entry["sha"], group, record["sha256"]))

    interactions = dict.fromkeys(sorted(_KINDS), 0)
    for row in source["interactions"]:
        if row["source"] in qt_translations:
            return _receipt(identity, {})
        if row["source"] in components:
            interactions[row["kind"]] += 1
    # Commit to the exact modules and package manifests whose original Git
    # bytes were checked. The protected observation already holds their rows.
    facts.update(supplement=rows, gaps=gaps, interactions=interactions,
                 qt_xml_excluded=inventory.get(QT_REFERENCE, {}).get("sha") == _QT_XML_OID,
                 observation_sha256=source["observation_sha256"],
                 scope_sha256=_digest(scope), members_sha256=_digest(verified_members))
    facts["imports"] = _import_binding(identity, facts, _import_sites(source, components), paths, inventory)
    facts["imports"]["dynamic"] = _dynamic_sites(source, components)
    return _receipt(identity, facts, eligible, unsupported)


def build_receipt(identity: dict, profile: dict, observation: dict, *, overflow=None) -> dict:
    """A missing or untrusted inventory cannot establish even an empty population."""
    if not _identity_ok(identity):
        return _receipt({}, {})
    try:
        return _collect(identity, profile, observation, overflow)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return _receipt(identity, {})


def valid_receipt(receipt: object, identity: dict) -> bool:
    """Check shape and arithmetic after protected readback, including negative states."""
    if not _identity_ok(identity) or not isinstance(receipt, dict):
        return False
    version = receipt.get("version")
    if version not in (_LEGACY, _PRIMARY, SUPPLEMENTED, VERSION):
        return False
    if any(type(receipt.get(key)) is not int or not 0 <= receipt[key] < 2**63 for key in _COUNTS):
        return False
    facts = receipt.get("facts")
    if not isinstance(facts, dict):
        return False
    if not facts:
        return receipt == _receipt(identity, {}, version=version)
    digests = {"observation_sha256", "scope_sha256"}
    if version != _LEGACY:
        digests.add("members_sha256")
    extra = {"supplement", "gaps", "qt_xml_excluded"} if version in (SUPPLEMENTED, VERSION) else set()
    if version == VERSION:
        extra.add("imports")
        binding = facts.get("imports")
        if (not isinstance(binding, dict)
                or set(binding) != {"version", "sites_sha256", "inventory_sha256", "origin_sha256",
                                    "shadowed", "ambiguous", "dynamic"}
                or binding["version"] != IMPORTS or not _sha256(binding["sites_sha256"])
                or not _sha256(binding["inventory_sha256"])
                or not isinstance(binding["dynamic"], dict)
                or any(not _path(path) or not path.lower().endswith(".py")
                       or not isinstance(lines, list) or not lines
                       or any(type(n) is not int or n < 1 for n in lines) or lines != sorted(lines)
                       for path, lines in binding["dynamic"].items())
                or any(not isinstance(names, list) or any(not isinstance(k, str) or not k for k in names)
                       or names != sorted(set(names)) or (binding["origin_sha256"] is None and names)
                       for names in (binding["shadowed"], binding["ambiguous"]))
                or (binding["origin_sha256"] is not None
                    and (receipt["missing"] or not _sha256(binding["origin_sha256"])))):
            return False
    if set(facts) != {*_GROUPS, *digests, "interactions", *extra}:
        return False
    if version in (SUPPLEMENTED, VERSION):
        gaps = facts["gaps"]
        if (type(facts["qt_xml_excluded"]) is not bool
                or not isinstance(gaps, dict) or not gaps.keys() <= _GAPS
                or any(type(count) is not int or count <= 0 for count in gaps.values())
                or sum(gaps.values()) != receipt["missing"]
                or not _valid_supplement(facts["supplement"], current=version == VERSION)
                or len(facts["supplement"]) > receipt["observed"]
                or (facts["qt_xml_excluded"] and (not receipt["unsupported"] or QT_REFERENCE in facts["supplement"]))):
            return False
    for key in digests:
        if (not isinstance(facts[key], str) or not re.fullmatch("[0-9a-f]{64}", facts[key])
                or not facts[key].strip("0")):
            return False
    interactions = facts["interactions"]
    if not isinstance(interactions, dict) or set(interactions) != _KINDS:
        return False
    counts = [facts[group] for group in _GROUPS]
    counts.extend(interactions.values())
    if any(type(value) is not int or not 0 <= value < 2**63 for value in counts):
        return False
    if (facts["scope_sha256"] == _digest([])) != (receipt["eligible"] + receipt["unsupported"] == 0):
        return False
    if not facts["components"] and any(interactions.values()):
        return False
    if version != _LEGACY and (facts["members_sha256"] == _digest({})) != (
            facts["components"] + facts["dependency_declarations"] == 0):
        return False
    return receipt == _receipt(identity, facts, receipt["eligible"], receipt["unsupported"], version=version)


def evaluation_input(receipt: dict, repo: dict, context: dict) -> dict | None:
    """Only a current, witnessed receipt may supply input for a new grade."""
    if not isinstance(receipt, dict) or receipt.get("version") != VERSION:
        return None
    return _rejoin(receipt, repo, context)


def verified_projection(receipt: dict, repo: dict, context: dict) -> bool:
    """Check the original input projection without grading historical evidence."""
    return _rejoin(receipt, repo, context) is not None


def _rejoin(receipt: dict, repo: dict, context: dict) -> dict | None:
    try:
        snapshot = context["prior_stage_results"]["immutable_repository_snapshot"]["snapshot"]
        if (receipt["version"] not in (_PRIMARY, SUPPLEMENTED, VERSION) or receipt["status"] != "verified"
                or not valid_receipt(receipt, {k: snapshot[k] for k in _ID})
                or repo.get("snapshot_tree_sha") != snapshot["tree_sha"]):
            return None
        # Recompute the observation digest, including evidence locations. The
        # witness compares its stored digest, not every mutable observation row.
        source = verified_observation(repo, context)
        facts = receipt["facts"]
        if source is None or source["observation_sha256"] != facts["observation_sha256"]:
            return None
        if receipt["version"] in (SUPPLEMENTED, VERSION):
            _join(source, facts["supplement"])
        modules = {row["path"]: row for row in source["components"] if _eligible(row["path"])
                   and not (row["path"] == QT_REFERENCE and facts.get("qt_xml_excluded"))}
        manifests = {row["path"]: row for row in source["dependency_declarations"]
                     if not any(part.casefold() in SKIP_PARTS for part in row["path"].split("/"))}
        members = {path: row["evidence"]["observed_text_sha256"]
                   for group in (modules, manifests) for path, row in group.items()}
        infrastructure = {row["path"] for row in source["declared_infrastructure"]
                          if _group(row["path"], {"mode": "100644"}) == "declared_infrastructure"}
        if (not modules or len(modules) != facts["components"]
                or len(infrastructure) != facts["declared_infrastructure"]
                or len(manifests) != facts["dependency_declarations"]
                or _digest(members) != facts["members_sha256"]):
            return None

        python = {path for path, row in modules.items() if row["language"] == "python"}
        nodes = {}
        for path, row in sorted(modules.items()):
            directory = path.rpartition("/")[0]
            marker = "__init__.py" if path in python else "package.json"
            marker = f"{directory}/{marker}" if directory else marker
            nodes[path] = {"language": row["language"], "sha256": members[path],
                           "same_directory_marker": marker if marker in members else None,
                           "unresolved_imports": 0}
        counts = dict.fromkeys(_KINDS, 0)
        for row in source["interactions"]:
            if row["source"] in nodes:
                counts[row["kind"]] += 1
        if counts != facts["interactions"]:
            return None
        sites = _import_sites(source, nodes)
        if receipt["version"] == VERSION:
            if _dynamic_sites(source, nodes) != facts["imports"]["dynamic"]:
                return None
            rows, matches, unknown = _import_projection(receipt["identity"], facts, python, sites)
            projection = {"version": EVALUATOR_INPUT, "import_classifications": rows}
        else:
            # Never reinterpret archived v2/v3 sites using today's origins.
            projection = {"version": PREVIOUS_INPUT}
            matches, unknown = Counter(), Counter()
            for path, line, name, count in sites:
                target = _python_import_base(path, name, python) if path in python else None
                if target is None:
                    unknown[path] += count
                else:
                    matches[path, target, line] += count
        for path in nodes:
            nodes[path]["unresolved_imports"] = unknown[path]
        edges = [{"source": path, "target": target, "line": line, "observations": count}
                 for (path, target, line), count in sorted(matches.items())]
        return {**projection, "receipt": deepcopy(receipt), "source_modules": nodes,
                "package_manifests": {p: members[p] for p in manifests},
                "python_import_base_matches": edges, "runtime_verified": False, "ownership_verified": False}
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return None
