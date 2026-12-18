"""Canonical union of already-measured complexity on one authorized snapshot.

The trusted adapters must resolve the immutable Git tree, authorization, run
and ledger and provide the successful observations directly from their
producers. Matching checksums do not authenticate a persisted report, guessed
measurement, client-provided input, or evidence copied from another run.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import re

from nico.exact_source_python_measurement_v1 import (
    METHOD, NICO, QT_REFERENCE, AcceptedMeasurement, CapturedBlob,
    PythonMeasurementBatch, RunBinding, TreeMember, _digest, _identifier, _member,
    _oid, _path, _role, reviewed_selector_oid,
)
from nico.full_assessment_complexity_evidence import SOURCE_SUFFIXES, _is_source_path
from nico.verified_complexity_view_v1 import VerifiedComplexity

_MAX = 20_000
_PRODUCTION_FILE_CAP = 600_000
_PRODUCTION_TOTAL_CAP = 90 * 1024 * 1024 + 90 * 240_000
_PRODUCTION_METHODS = frozenset({
    "nico-bounded-complexity-v1", "nico-bounded-complexity-v2",
    "nico.typescript_ast_complexity.v1",
})
_PYTHON_SCHEMA = "nico.exact-source-python-measurement.v1"
_QT_XML_OID = "4aa7611b9bdeb174607810572d0ac79720edad14"
_PYTHON_ROLES = ("ci_python", "support_python")
_PYTHON_MISS_REASONS = frozenset({
    "per_file_limit", "deadline_unexamined", "bytes_not_available", "blob_integrity",
    "unresolved_lfs_pointer", "measurement_unavailable",
})
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class AuthoritativeSourceInventory:
    """Authorized exact-commit/tree resolver output; includes unmeasured paths."""

    binding: RunBinding
    supported_tree: tuple[TreeMember, ...]


@dataclass(frozen=True, slots=True)
class ProductionObservation:
    """The production executor must bind the exact bytes that it measured."""

    captured: CapturedBlob
    measured_input_sha256: str
    outcome: str


@dataclass(frozen=True, slots=True)
class ProductionMeasurementBatch:
    """Trusted production executor output, not inferred from a report."""

    binding: RunBinding
    stage_id: str
    observed_tree_members_sha256: str
    profile_sha256: str
    analyzer_version: str
    observations: tuple[ProductionObservation, ...]


@dataclass(frozen=True, slots=True)
class CanonicalComplexityUnion:
    # Pass only projection to the renderer inside the authorized operation.
    projection: VerifiedComplexity
    files_measured: int
    observed_supported_files: int
    meets_99_percent: bool
    meets_100_percent: bool
    production_measured: int
    ci_python_measured: int
    support_python_measured: int
    gap_counts: tuple[tuple[str, str, int], ...]
    python_batch_sha256: str | None
    union_sha256: str


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _sha(value):
    return type(value) is str and _SHA256.fullmatch(value) and value != "0" * 64


def _source_bytes_hash(captured, item):
    raw = captured.data
    _require(captured.oid == item.oid and type(raw) is bytes and len(raw) == item.size
             and len(raw) <= _PRODUCTION_FILE_CAP, "production_input_path_blob_mismatch")
    _require(hashlib.sha1(b"blob " + str(item.size).encode("ascii") + b"\0" + raw,
                         usedforsecurity=False).hexdigest() == item.oid,
             "production_input_blob_integrity")
    _require(not raw.startswith((b"version https://git-lfs.github.com/spec/v1\n",
                                 b"version https://git-lfs.github.com/spec/v1\r\n")),
             "production_unresolved_lfs")
    # Replacement-decoded or otherwise transformed input is not exact source.
    raw.decode("utf-8", errors="strict")
    return hashlib.sha256(raw).hexdigest()


def _inventory(authority):
    _require(type(authority) is AuthoritativeSourceInventory and type(authority.binding) is RunBinding,
             "authorized_inventory_required")
    binding = authority.binding
    _require(all(_identifier(value) for value in asdict(binding).values())
             and binding.repository.casefold() == NICO and _oid(binding.commit_sha)
             and _oid(binding.snapshot_tree_sha), "invalid_source_binding")
    _require(type(authority.supported_tree) is tuple and 0 < len(authority.supported_tree) <= _MAX,
             "bounded_complete_inventory_required")
    paths, by_hash = {}, {}
    for item in authority.supported_tree:
        _require(_member(item, allowed_modes={"100644", "100755", "120000"})
                 and item.path not in paths and item.path.lower().endswith(SOURCE_SUFFIXES),
                 "invalid_or_duplicate_inventory_path")
        fingerprint = hashlib.sha256(item.path.encode("utf-8")).hexdigest()
        _require(fingerprint not in by_hash, "path_hash_collision")
        role = _role(item.path) if item.mode != "120000" else None
        if _is_source_path(item.path):
            _require(role is None and item.path != QT_REFERENCE, "complexity_scope_overlap")
            role = "production"
        elif item.path == QT_REFERENCE and item.mode in {"100644", "100755"} and item.oid == _QT_XML_OID:
            # Exact previously identified Qt XML blob only; all revisions keep
            # this observed path in the denominator and never count it as code.
            role = "non_code"
        paths[item.path] = item, role or "unmeasured", fingerprint
        by_hash[fingerprint] = item.path
    order = sorted(paths)
    return order, paths, by_hash, _digest([
        (path, paths[path][0].mode, paths[path][0].oid, paths[path][0].size) for path in order
    ])


def _profile_paths(profile, field, paths, *, required=True):
    members = profile.get(field, None if required else [])
    _require(type(members) is list and len(members) <= _MAX
             and all(_path(path) and (not required or path in paths) for path in members)
             and members == sorted(set(members)), "invalid_legacy_profile_membership:" + field)
    return set(members)


def _python_members(python, binding, tree_digest, paths, by_hash, accepted, gaps):
    eligible = Counter(role for _, role, _ in paths.values() if role in _PYTHON_ROLES)
    if python is None:
        for role in _PYTHON_ROLES:
            gaps[role, "python_stage_unavailable"] += eligible[role]
        return
    expected_selector = reviewed_selector_oid(binding)
    _require(type(python) is PythonMeasurementBatch and python.binding == binding
             and python.observed_tree_members_sha256 == tree_digest
             and python.selector_oid == expected_selector and python.method == METHOD
             and python.eligible == tuple((role, eligible[role]) for role in _PYTHON_ROLES)
             and type(python.accepted) is tuple and len(python.accepted) <= sum(eligible.values())
             and type(python.missed) is tuple and len(python.missed) <= 2 * len(_PYTHON_MISS_REASONS),
             "python_run_tree_or_scope_mismatch")
    successes, failures, seen_reasons, order = Counter(), Counter(), set(), []
    for row in python.accepted:
        _require(type(row) is AcceptedMeasurement and _sha(row.path_sha256)
                 and _sha(row.measurement_sha256) and _oid(row.blob_oid)
                 and row.role in _PYTHON_ROLES and row.path_sha256 in by_hash,
                 "invalid_python_observation")
        path = by_hash[row.path_sha256]
        item, role, _ = paths[path]
        _require(path not in accepted and role == row.role and item.oid == row.blob_oid
                 and item.mode in {"100644", "100755"}, "python_duplicate_or_wrong_blob")
        accepted[path] = (item.oid, role, row.measurement_sha256)
        successes[role] += 1
        order.append(row.path_sha256)
    for miss in python.missed:
        _require(type(miss) is tuple and len(miss) == 3, "invalid_python_gap")
        role, reason, count = miss
        _require(role in _PYTHON_ROLES and type(reason) is str and reason in _PYTHON_MISS_REASONS
                 and type(count) is int and 0 < count <= eligible[role]
                 and (role, reason) not in seen_reasons, "invalid_or_duplicate_python_gap")
        seen_reasons.add((role, reason))
        failures[role] += count
        gaps[role, reason] += count
    status = "unavailable" if not order else "partial" if seen_reasons else "complete"
    _require(order == sorted(order) and python.missed == tuple(sorted(python.missed))
             and python.status == status and all(successes[r] + failures[r] == eligible[r] for r in _PYTHON_ROLES)
             and python.batch_sha256 == _digest([
                 _PYTHON_SCHEMA, asdict(binding), tree_digest, expected_selector, METHOD,
                 python.eligible, python.missed, status, [asdict(row) for row in python.accepted],
             ]), "python_batch_commitment_mismatch")


def reconcile_authorized_complexity(authority: AuthoritativeSourceInventory,
                                    production: ProductionMeasurementBatch,
                                    python: PythonMeasurementBatch | None, *,
                                    profile: dict) -> CanonicalComplexityUnion:
    """No analyzer, service or stored-receipt reads. Invalid evidence raises;
    the caller should keep the existing verified production fraction unchanged.
    """
    order, paths, by_hash, tree_digest = _inventory(authority)
    binding = authority.binding
    _require(type(production) is ProductionMeasurementBatch and production.binding == binding
             and production.observed_tree_members_sha256 == tree_digest
             and _identifier(production.stage_id) and type(production.analyzer_version) is str
             and production.analyzer_version in _PRODUCTION_METHODS
             and type(production.observations) is tuple and len(production.observations) <= len(paths),
             "production_run_tree_or_scope_mismatch")
    _require(type(profile) is dict and profile.get("inventory_complete") is True
             and profile.get("coverage_denominator_scope") == "complete_source_inventory"
             and _sha(production.profile_sha256) and production.profile_sha256 == _digest(profile),
             "legacy_profile_binding_mismatch")
    production_paths = {p for p in order if paths[p][1] == "production"}
    excluded = _profile_paths(profile, "complexity_excluded_paths", paths)
    analyzed = _profile_paths(profile, "analyzed_source_paths", paths)
    # The sampled profile may include non-source metadata outside this denominator.
    sampled = _profile_paths(profile, "sampled_paths", paths, required=False)
    sample_unanalyzed = _profile_paths(profile, "sampled_unanalyzed_source_paths", paths)
    unavailable = _profile_paths(profile, "unavailable_paths", paths, required=False)
    size_excluded = _profile_paths(profile, "size_excluded_paths", paths, required=False)
    totals = {"observed_source_files": len(paths), "eligible_source_files": len(production_paths),
              "complexity_excluded_source_files": len(excluded), "analyzed_source_files": len(analyzed),
              "sampled_eligible_source_files": len(sampled & production_paths),
              "unsampled_eligible_source_files": len(production_paths - sampled)}
    _require(excluded == set(paths) - production_paths and analyzed <= production_paths & sampled
             and sample_unanalyzed == (production_paths & sampled) - analyzed
             and all(type(profile.get(k)) is int and profile[k] == v for k, v in totals.items()),
             "legacy_profile_population_mismatch")

    accepted, gaps = {}, Counter()
    charged = 0
    for row in production.observations:
        _require(type(row) is ProductionObservation and type(row.captured) is CapturedBlob
                 and _path(row.captured.path) and row.captured.path in analyzed
                 and row.captured.path not in accepted and row.outcome == "analyzed"
                 and _sha(row.measured_input_sha256), "unverified_or_duplicate_production_measurement")
        item = paths[row.captured.path][0]
        charged += item.size
        _require(item.mode in {"100644", "100755"} and charged <= _PRODUCTION_TOTAL_CAP
                 and row.measured_input_sha256 == _source_bytes_hash(row.captured, item),
                 "production_measurement_not_bound_to_exact_bytes")
        accepted[item.path] = (item.oid, "production", row.measured_input_sha256)
    _require(set(accepted) == analyzed, "production_measurement_membership_mismatch")
    _python_members(python, binding, tree_digest, paths, by_hash, accepted, gaps)

    for path in order:
        if path in accepted:
            continue
        item, role, _ = paths[path]
        if role == "production":
            reason = ("symlink_not_followed" if item.mode == "120000" else
                      "sampled_not_analyzed" if path in sampled else
                      "size_limit_recorded" if path in size_excluded else
                      "unavailable_recorded" if path in unavailable else
                      "unsampled_exact_reason_unverified")
        elif role in _PYTHON_ROLES:
            continue  # Exact cohort counts above, without guessing miss path/reason joins.
        elif role == "non_code":
            reason = "qt_translation_xml"
        else:
            reason = ("symlink_not_followed" if item.mode == "120000" else
                      "qt_applicability_unverified" if path == QT_REFERENCE else
                      "outside_measured_scopes")
        gaps[role, reason] += 1
    total, measured = len(paths), len(accepted)
    gap_counts = tuple((role, reason, n) for (role, reason), n in sorted(gaps.items()) if n)
    _require(total == measured + sum(count for _, _, count in gap_counts),
             "union_membership_nonconservation")
    members = tuple((path, paths[path][0].oid, paths[path][1]) for path in order)
    observed = tuple((path, accepted[path][0], accepted[path][1]) for path in order if path in accepted)
    view = VerifiedComplexity(**asdict(binding), stage_id=production.stage_id,
                              profile_sha256=production.profile_sha256, inventory=members, analyzed=observed)
    python_digest = python.batch_sha256 if python is not None else None
    commitment = _digest(["nico.canonical-complexity-union.v1", asdict(binding), production.stage_id,
                          production.profile_sha256, production.analyzer_version, tree_digest, python_digest,
                          [(paths[p][2], *accepted[p]) for p in order if p in accepted], gap_counts])
    counts = Counter(role for _, role, _ in accepted.values())
    return CanonicalComplexityUnion(view, measured, total, 100 * measured >= 99 * total,
                                    measured == total, counts["production"], counts["ci_python"],
                                    counts["support_python"], gap_counts, python_digest, commitment)
