"""Classify an accepted immutable source before ordinary requester issuance."""
from itertools import chain
import re

from nico.full_assessment_complexity_evidence import CPP_SOURCE_SUFFIXES
from nico.native_build_report_status import _mapping, _source_present
from nico.node_scanner_applicability_v1 import justified_inapplicability
from nico.scanner_applicability_v1 import _repository_signals
from nico.snapshot_execution_inputs import verified_inventory_paths


def _native_rows(section, key="scanner_execution_records"):
    return [row for row in section.get(key) or [] if isinstance(row, dict)
            and (row.get("scanner_name") or row.get("tool")) == "cppcheck"]


def _snapshot_tree(stages, commit):
    snapshot = _mapping(_mapping(stages.get("immutable_repository_snapshot")).get("snapshot"))
    tree = snapshot.get("tree_sha")
    if (snapshot.get("status") == "attached" and snapshot.get("exact_commit_verified") is True
            and snapshot.get("commit_sha") == commit and re.fullmatch("[a-f0-9]{40}", str(commit))
            and isinstance(tree, str) and re.fullmatch("[a-f0-9]{40}", tree)):
        return tree
    return None


def _confirmed_ordinary(stages, commit, tree):
    if not tree:
        return False
    repository = _mapping(_mapping(stages.get("repository_and_delivery_evidence")).get("repository_evidence"))
    manifest = repository.get("execution_input_manifest")
    if manifest is None:
        # Legacy records may predate the execution manifest. Accept the stored
        # exact-commit, complete scanner inventory only for an explicit exclusion.
        scanners = _mapping(stages.get("dependency_security_static_analysis"))
        rows = _native_rows(scanners) + _native_rows(scanners, "not_applicable_scanner_records")
        return any(row.get("applicable") is False and row.get("commit_sha") == commit
                   and justified_inapplicability(row.get("applicability_evidence"), "cppcheck", commit)
                   for row in rows)
    paths = verified_inventory_paths(manifest, commit, tree)
    return paths is not None and "CMakeLists.txt" not in paths


def _native_inputs(stages, canonical, commit):
    repository = _mapping(_mapping(stages.get("repository_and_delivery_evidence")).get("repository_evidence"))
    manifest = _mapping(repository.get("execution_input_manifest"))
    lists = (manifest.get(key) for key in ("inventory_paths", "selected_paths", "unverified_paths", "excluded_paths"))
    paths = chain(_mapping(manifest.get("members")), *(items for items in lists if isinstance(items, list)))
    if any(isinstance(path, str) and path.lower().endswith(CPP_SOURCE_SUFFIXES) for path in paths):
        return True
    if _source_present(canonical, commit) or _repository_signals(canonical)["cpp_source"]:
        return True
    scanner = _mapping(stages.get("dependency_security_static_analysis"))
    if canonical.get("cpp_worker_child") or scanner.get("cpp_worker_child") or _source_present(scanner, commit):
        return True
    for section in (scanner, canonical, _mapping(canonical.get("assessment"))):
        for key in ("requested_scanner_records", "scanner_execution_records", "not_applicable_scanner_records"):
            for row in _native_rows(section, key):
                count = _mapping(row.get("cppcheck_source_coverage")).get("requested_target_count")
                if (row.get("cpp_build_evidence") or row.get("worker_provenance")
                        or row.get("applicable") is True or row.get("applicability_state") == "applicable"
                        or row.get("completed") is True or type(count) is int and count > 0):
                    return True
    return False


def ordinary_source_verified(record, canonical):
    stages = record["stage_results"]
    commit = record["identity"]["commit_sha"]
    tree = _snapshot_tree(stages, commit)
    return not _native_inputs(stages, canonical, commit) and _confirmed_ordinary(stages, commit, tree)
