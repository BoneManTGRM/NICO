"""Bind collector observations, never decoded text or a scanner count, to a Git inventory."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
import subprocess
import time

from nico.full_assessment_complexity_evidence import _is_source_path
from nico.snapshot_execution_inputs import execution_input_manifest, matches_tree

KEY = "source_acquisition_v1"
GITHUB = {"github_api_exact_revision", "credential_free_exact_sha_git"}
HOSTED = {"gitlab", "bitbucket_cloud", "azure_devops"}


def _require(condition):
    if not condition:
        raise ValueError("source_acquisition_binding_mismatch")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _root(entries):
    """Recompute the Git tree bottom up. A prefix ending at NUL is not a complete inventory."""
    dirs = {"": {}}
    for path, item in entries.items():
        _require(path and not any(part in ("", ".", "..", ".git") for part in path.split("/")))
        parent, _, name = path.rpartition("/")
        mode, oid = item["mode"], item["sha"]
        _require(re.fullmatch("[0-9a-f]{40}", oid))
        if mode == "040000":
            dirs.setdefault(path, {})
        else:
            _require(mode in ("100644", "100755", "120000", "160000"))
            dirs.setdefault(parent, {})[name] = (mode, oid)
        while parent:
            dirs.setdefault(parent, {})
            parent = parent.rpartition("/")[0]
    for path in sorted(dirs, key=len, reverse=True):
        rows = dirs[path]
        data = b"".join(mode.encode() + b" " + name.encode() + b"\0" + bytes.fromhex(oid)
                        for name, (mode, oid) in sorted(rows.items(),
                            key=lambda pair: (pair[0] + ("/" if pair[1][0] == "40000" else "")).encode()))
        tree = hashlib.sha1(f"tree {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
        if not path:
            return tree
        parent, _, name = path.rpartition("/")
        _require(name not in dirs[parent])
        if path in entries:
            _require(entries[path]["sha"] == tree)
        dirs[parent][name] = ("40000", tree)


def bind_checkout(profile, repo, revision, *, limits=None):
    """Read the local object database only. Leave analyzer selection and text unchanged."""
    from nico.snapshot_repository_evidence import _bounded_git_bytes, snapshot_capture

    if limits is None:
        limits = {}
    limits.update(inventory_seconds=30, inventory_bytes=8 * 1024 * 1024)
    deadline = time.monotonic() + limits["inventory_seconds"]
    env = dict(snapshot_capture._git_environment(repo.parent), GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1")

    def read(*args, limit):
        return _bounded_git_bytes(repo, env, args, limit=limit, deadline=deadline)

    profile["tree_collection_succeeded"] = False
    try:
        _require(re.fullmatch("[0-9a-f]{40}", revision))
        commit, tree = read("show", "-s", "--format=%H%x00%T", "HEAD", limit=200).strip().decode().split("\0")
        _require(commit == revision)
        raw = read("ls-tree", "-r", "-z", "-l", commit, limit=limits["inventory_bytes"])
        _require(not raw or raw.endswith(b"\0"))
        entries = {}
        for row in raw.split(b"\0")[:-1]:
            metadata, path = row.decode("utf-8").split("\t", 1)
            mode, kind, oid, size = metadata.split()
            _require(path not in entries)
            if mode == "160000":
                _require(kind == "commit" and size == "-")
            else:
                _require(kind == "blob" and re.fullmatch("[0-9]+", size))
            entries[path] = dict(mode=mode, type=kind, sha=oid, size=None if size == "-" else int(size))
        _require(_root(entries) == tree)
        # Untracked samples cannot enter the committed population.
        _require(set(profile["files"]) <= entries.keys())
        missing = {p for p in entries.keys() - set(profile["tree_paths"]) if _is_source_path(p)}
        profile["unavailable_paths"] = sorted(set(profile["unavailable_paths"]) | missing)
        profile.update(tree_sha=tree, raw_blob_inventory=entries, tree_paths=sorted(entries),
                       tree_collection_succeeded=True,
                       submodule_entries=[dict(path=p, commit_sha=e["sha"]) for p, e in entries.items()
                                          if e["mode"] == "160000"],
                       symlink_paths_not_followed=sorted(p for p, e in entries.items() if e["mode"] == "120000"))
    except (OSError, ValueError, subprocess.SubprocessError):
        profile["unavailable"].append("Committed source inventory could not be verified.")


def _identity(context, snapshot, repo, complexity):
    provider = snapshot["provider"]
    github = provider == "github"
    _require(github or provider in HOSTED)
    sha = snapshot["commit_sha"]
    _require(snapshot["status"] == repo["status"] == "attached" and sha
             and (not snapshot.get("expected_commit_sha") or snapshot["expected_commit_sha"].lower() == sha.lower())
             and snapshot["snapshot_id"] == repo["assessment_snapshot_id"]
             and repo["repository_provider"] == provider)
    for key in ("repository_provider", "provider"):
        if context.get(key):
            from nico.hosted_provider_comprehensive_runtime_v1 import _provider
            _require(_provider(context[key]).value == provider)
    # Older requests bind the revision in the authorization marker.
    from nico.exact_commit_binding import expected_commit_sha
    marker = expected_commit_sha({"authorized_by": context.get("authorized_by")})
    _require(not marker or marker == sha.lower())
    for key in ("expected_commit_sha", "commit_sha", "snapshot_commit_sha"):
        if context.get(key):
            _require(context[key].lower() == sha.lower())
    for key in ("snapshot_id", "assessment_snapshot_id"):
        if context.get(key):
            _require(context[key] == snapshot["snapshot_id"])
    identity = dict(run_id=context["run_id"], repository=context["repository"],
                    customer_id=context.get("customer_id") or "default_customer",
                    project_id=context.get("project_id") or "default_project",
                    snapshot_id=snapshot["snapshot_id"])
    _require(all(value and snapshot.get(k) == value for k, value in identity.items()))
    identity.update(snapshot_commit_sha=sha, snapshot_tree_sha=snapshot["tree_sha"])
    prefix = "github_api" if github else provider
    for row, role, suffix in ((repo, "repo", "read_only"), (complexity, "complexity", "complexity")):
        material = f"snapshot_{role}|{identity['run_id']}|{identity['repository']}|{identity['snapshot_id']}"
        expected = "evidence_snapshot_" + role + "_" + hashlib.sha256(material.encode()).hexdigest()[:20]
        _require(row["evidence_id"] == expected and row["source"] == f"{prefix}_snapshot_bound_{suffix}"
                 and all(row.get(k) == v for k, v in identity.items())
                 and row.get("repository_provider", provider) == provider)
    _require("execution_input_manifest" not in complexity and "required_source_acquisition" not in complexity
             and "required_source_evidence_complete" not in complexity)
    coverage = complexity["profile_coverage"]
    _require(coverage["version"] == "nico.repository_profile_coverage.v1"
             and coverage["sampled_paths"][:40] == repo["file_evidence"]["sampled_paths"]
             and len(coverage["sampled_paths"]) == repo["file_evidence"]["files_profiled"] == complexity["profiled_file_count"]
             and coverage["analyzed_source_paths"] == complexity["analyzed_source_paths"]
             and len(coverage["analyzed_source_paths"]) == complexity["files_analyzed"]
             and set(coverage["analyzed_source_paths"]) <= set(coverage["sampled_paths"]))
    if not github:
        _require(repo["provider_repository_id"] == snapshot["provider_repository_id"]
                 and repo["repository_metadata"]["repository_id"] == snapshot["provider_repository_id"]
                 and repo["repository_metadata"]["provider"] == provider
                 and repo["repository_provider_instance"] == snapshot["provider_instance"])
        _require(snapshot["provider_source_fingerprint"] == repo["provider_source_fingerprint"]
                 == snapshot["tree_sha"] and snapshot["tree_identity_type"] == "provider_snapshot_manifest_sha256")
    _require(repo["file_evidence"]["snapshot_commit_sha"] == sha
             and repo["repository_metadata"]["commit_sha"] == sha
             and repo["repository_metadata"]["tree_sha"] == snapshot["tree_sha"]
             and repo["repository_metadata"]["full_name"] == identity["repository"])
    if snapshot.get("provider_access_observed") is True or not github:
        _require(repo["provider_access_mode"] == snapshot["access_mode"]
                 and repo["provider_credential_used"] is snapshot["credential_used"])
    for key in ("provider_access_mode", "provider_credential_used"):
        if key in context and context[key] is not None:
            _require(context[key] == repo[key])
    return dict(identity, provider=provider, fingerprint=repo["provider_source_fingerprint"],
                instance=repo["repository_provider_instance"], access=repo["provider_access_mode"],
                credential_used=repo["provider_credential_used"])


def _binding(identity, route, manifest, coverage):
    _require(route in GITHUB if identity["provider"] == "github" else route == "exact_provider_checkout")
    _require(manifest["schema"] == "nico.snapshot-execution-inputs.v1"
             and manifest["manifest_sha256"] == _digest({k: v for k, v in manifest.items() if k != "manifest_sha256"})
             and manifest["snapshot_commit_sha"] == identity["snapshot_commit_sha"])
    inventory = set(manifest["inventory_paths"])
    _require(sorted(inventory) == manifest["inventory_paths"])
    if route in GITHUB:
        _require(manifest["snapshot_tree_sha"] == identity["snapshot_tree_sha"])
        if inventory and identity["snapshot_tree_sha"]:
            from nico.snapshot_repository_evidence import _exact_source_identity
            fingerprint, _ = _exact_source_identity(identity["repository"], identity["snapshot_commit_sha"],
                                                    identity["snapshot_tree_sha"], list(inventory), [])
            _require(fingerprint == identity["fingerprint"])
    members = manifest["members"]
    excluded = set(manifest["excluded_paths"])
    _require(sorted(set(manifest["selected_paths"]) - members.keys()) == manifest["unverified_paths"]
             and not members.keys() & excluded and members.keys() <= inventory
             and members.keys() <= set(manifest["selected_paths"]))
    for record in members.values():
        _require(type(record["bytes"]) is int and record["bytes"] >= 0
                 and re.fullmatch("[0-9a-f]{40}", record["blob_sha"])
                 and re.fullmatch("[0-9a-f]{64}", record["sha256"]))
    modules = {m["path"] for m in coverage["submodule_entries"]}
    eligible = {path for path in inventory - modules if _is_source_path(path)}
    acquired = eligible & members.keys()
    verified = (manifest["snapshot_identity_verified"] is True and manifest["inventory_complete"] is True
                and coverage["inventory_complete"] is True)
    if verified:
        _require(set(coverage["sampled_paths"]) <= inventory and members.keys() <= set(coverage["sampled_paths"]))
        _require(len(eligible) == coverage["eligible_source_files"] and modules <= excluded
                 and (route not in GITHUB or manifest["snapshot_tree_sha"] == identity["snapshot_tree_sha"]))
    state = ("unavailable" if not verified else "not_applicable" if not eligible else
             "complete" if acquired == eligible else "incomplete")
    return dict(identity, route=route, state=state, git_tree=manifest["snapshot_tree_sha"],
                manifest_sha256=manifest["manifest_sha256"], eligible_sha256=_digest(sorted(eligible)),
                acquired_sha256=_digest(sorted(acquired)), coverage_sha256=_digest(coverage))


def attach(context, snapshot, profile, repo, complexity):
    identity = _identity(context, snapshot, repo, complexity)
    github = identity["provider"] == "github"
    entries = profile.get("raw_blob_inventory", {})
    tree = snapshot["tree_sha"] if github else profile.get("tree_sha", "")
    try:
        _require(snapshot.get("exact_commit_verified") is True and profile.get("tree_sha") == tree
                 and _root(entries) == tree and profile.get("tree_truncated") is False
                 and {p for p, e in entries.items() if e["type"] != "tree"} == set(profile["tree_paths"]))
    except (KeyError, TypeError, ValueError):
        profile["tree_collection_succeeded"] = False
    records = {p: r for p, r in profile.get("raw_input_records", {}).items()
               if p in entries and matches_tree(r, entries[p])
               and (github or r["mode"] == entries[p]["mode"])}
    manifest = execution_input_manifest(dict(profile, raw_input_records=records), dict(snapshot, tree_sha=tree))
    repo["execution_input_manifest"] = manifest
    if not github:
        repo["required_source_acquisition"] = "exact_provider_checkout"
    coverage = complexity["profile_coverage"]
    if not manifest["inventory_complete"] or not manifest["snapshot_identity_verified"]:
        _limit(coverage)
    binding = _binding(identity, repo["required_source_acquisition"], manifest, coverage)
    repo[KEY] = binding
    complexity[KEY] = deepcopy(binding)
    repo["required_source_evidence_complete"] = binding["state"] == "complete"
    coverage[KEY] = binding["state"]
    coverage["acquisition_identity"] = _projection(binding)


# Stored only on the two evidence envelopes. No environment or scanner claim
# authenticates this collector. Integrity digests are not provider attestations.
_EXECUTION = "acquisition_execution_v1"
_LIMIT_KEYS = frozenset("""
    file_limit per_file_bytes client_budget_seconds request_ceiling_seconds
    archive_bytes archive_connect_seconds archive_read_seconds source_files
    source_file_bytes source_total_bytes priority_files priority_file_bytes
    history_bytes init_seconds fetch_seconds identity_seconds listing_seconds
    batch_seconds checkout_bytes command_seconds rev_parse_seconds
    inventory_bytes inventory_seconds
""".split())


def execution_receipt(repo, execution_id, limits):
    binding = repo[KEY]
    _require(type(execution_id) is str
             and re.fullmatch("[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", execution_id))
    _require(type(limits) is dict and limits.keys() <= _LIMIT_KEYS
             and all(type(v) is int and v >= 0 for v in limits.values()))
    verified = binding["state"] != "unavailable"
    body = {key: binding[key] for key in (
        "provider", "snapshot_id", "snapshot_commit_sha", "snapshot_tree_sha",
        "git_tree", "route", "state", "manifest_sha256")}
    body.update(execution_id=execution_id, binding_sha256=_digest(binding),
                limits=dict(limits), aggregate_worker_deadline_seconds=None,
                deployment_id=None, railway_snapshot_id=None, image_digest=None,
                provider_attestation="unverified", live_credit=False)
    for key in ("eligible_sha256", "acquired_sha256"):
        body[key] = binding[key] if verified else None
    return dict(body, receipt_sha256=_digest(body))


def _projection(binding):
    return {k: binding[k] for k in ("run_id", "snapshot_commit_sha", "repository", "manifest_sha256")}


def report_state(stages, identity):
    profiles = [stage["profile_coverage"] for stage in stages
                if isinstance(stage, dict) and stage.get("profile_coverage")]
    if not profiles or not any(KEY in p for p in profiles):
        return None
    first = profiles[0]
    stamp = first.get("acquisition_identity") or {}
    if (not isinstance(identity, dict) or not stamp.get("manifest_sha256") or stamp.get("run_id") != identity.get("run_id")
            or stamp.get("snapshot_commit_sha") != identity.get("commit_sha")
            or stamp.get("repository") != identity.get("repository")
            or any(p != first for p in profiles)):
        return "unavailable"
    state = first.get(KEY)
    if state in ("complete", "not_applicable"):
        if (first.get("inventory_complete") is not True or type(first.get("eligible_source_files")) is not int
                or (state == "not_applicable") != (first["eligible_source_files"] == 0)):
            return "unavailable"
        return state
    return "incomplete" if state == "incomplete" else "unavailable"


def _limit(coverage):
    from nico.repository_profile_coverage_v1 import source_coverage_metrics
    coverage.update(inventory_complete=False, coverage_denominator_scope="observed_paths_only",
                    eligible_source_coverage_percent=None, whole_repository_coverage_percent=None,
                    qualification="Source acquisition unavailable. No completion credit.")
    coverage["coverage_metrics"] = source_coverage_metrics(coverage)


def reuse(context, snapshot, repository, complexity):
    """Reject mismatched evidence before projection. Never mutate stored legacy evidence."""
    for item in (repository, complexity):
        _require(all(item[k] == item["evidence"][k] for k in
                     ("customer_id", "project_id", "repository", "run_id", "evidence_id", "source")))
    repo, comp = deepcopy(repository["evidence"]), deepcopy(complexity["evidence"])
    identity = _identity(context, snapshot, repo, comp)
    coverage = comp["profile_coverage"]
    other = repo["file_evidence"]["profile_coverage"]
    _require(_digest(coverage) == _digest(other))
    github = identity["provider"] == "github"
    current = any(KEY in obj for obj in (repo, comp, coverage)) or "acquisition_identity" in coverage
    _require(("required_source_acquisition" in repo) == (github or current)
             and ("execution_input_manifest" in repo) == (github or current))
    has_execution = _EXECUTION in repository
    _require(has_execution == (_EXECUTION in complexity) and (current or not has_execution))
    if current:
        _require("legacy_limited_report" not in repo)
        if coverage[KEY] != "unavailable":
            _require(snapshot.get("exact_commit_verified") is True)
        expected = _binding(identity, repo["required_source_acquisition"], repo["execution_input_manifest"],
                            {k: v for k, v in coverage.items() if k not in (KEY, "acquisition_identity")})
        _require(repo.get(KEY) == comp.get(KEY) == expected and coverage.get(KEY) == expected["state"]
                 and coverage.get("acquisition_identity") == _projection(expected)
                 and repo["required_source_evidence_complete"] is (expected["state"] == "complete"))
        if has_execution:
            saved = repository[_EXECUTION]
            _require(type(saved) is dict and type(complexity[_EXECUTION]) is dict)
            # Recompute using original observations only, never this reader's limits.
            original = execution_receipt(repo, saved.get("execution_id"), saved.get("limits"))
            _require(_digest(saved) == _digest(complexity[_EXECUTION]) == _digest(original))
    else:
        _require(type(repo["required_source_evidence_complete"]) is bool)
        if github:
            _binding(identity, repo["required_source_acquisition"], repo["execution_input_manifest"], coverage)
    if not has_execution:
        # Both older generations: retain original delivery eligibility only.
        repo.pop(KEY, None)
        comp.pop(KEY, None)
        repo["legacy_limited_report"] = (
            coverage[KEY] in {"complete", "incomplete", "not_applicable"}
            if current else repo["required_source_evidence_complete"]
        )
        repo["required_source_evidence_complete"] = False
        for view in (coverage, other):
            _limit(view)
            view[KEY] = "unavailable"
    repo["idempotent_reuse"] = comp["idempotent_reuse"] = True
    return repo, comp
