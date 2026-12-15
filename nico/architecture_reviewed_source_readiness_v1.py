"""Reviewed source-only facts for one NICO tree. Not an Architecture rubric.

These pins are the independently read Git tree and reviewed source relations for
this revision, not assessor-supplied labels. Never generalize to another tree,
enforce a release gate, or use this observation as a score input.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, TypedDict

KEY = "reviewed_source_readiness"
VERSION = "nico.architecture.reviewed_source_readiness.v1"
_REPO = "bonemantgrm/nico"
_COMMIT = "3651e708d577bd935381ecfa955af41b23ce75df"
_TREE = "3c05b2192f3594970237e0ecf2adaf5cbf226ac0"

_PINS: dict[str, tuple[str, int]] = {
    "CONTRIBUTING.md": ("809788a4485dc2db777f7e7f9c718dee9f972e04", 2860),
    "nico/comprehensive_api_controller.py": ("3a115baba3fe8c9da63aeea2833d971c7d856497", 58565),
    "nico/retained_pdf_exact_input_cache_v1.py": ("ff07000bf923ef13c92ca178fbae12cd7a1253c1", 23486),
    "ARCHITECTURE.md": ("e700868387aa319aaabf0c2655571faf0375dcfe", 11543),
    "tools/owned-typecheck-install/build_inputs.sh": ("5f9f75d430fb2c6cb78ab4ab907cbd6517d0bee7", 1499),
    "tools/owned-typecheck-install/stage_typecheck_reference.py": ("4a5b0f1fc46502b12d052e1ac255b4df6c89036e", 3612),
    "tools/owned-typecheck-install/historical_typescript_inputs.json.gz": ("4e2d556b08e1a26b014a1e891ebfaec03d707ff7", 55512),
    "tools/owned-typecheck-install/historical-overlay/apps/web/app/layout.tsx": ("58cea101afcf47c1698571750f909c8a9de6c1f3", 5577),
    "tools/owned-typecheck-install/historical-overlay/apps/web/next.config.js": ("41f4e09e497457f5beb821c5600928da76c14d12", 362),
    "nico/comprehensive_final_report_process_worker_v1.py": ("06c5e74aea6e978e8c692101c8ef0fea28f8c23e", 18210),
}
_OWNERSHIP_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


class SourceBinding(TypedDict):
    path: str
    git_blob_sha: str


class Obligation(TypedDict):
    id: str
    state: Literal["source_match", "unknown"]
    rule_reference: str
    observation: str
    source_bindings: list[SourceBinding]


class Readiness(TypedDict):
    version: str
    repository: str
    commit_sha: str
    tree_sha: str
    score_effect: Literal["none"]
    rubric_status: Literal["unapproved"]
    scope: Literal["reviewed_exact_source_only"]
    obligations: list[Obligation]


_ITEMS = (
    (
        "pdf.exact_cache_reprobe", "source_match", "CONTRIBUTING.md:49-50",
        "same_captured_inputs_reprobed_under_process_local_lock_before_restore",
        ("CONTRIBUTING.md", "nico/comprehensive_api_controller.py",
         "nico/retained_pdf_exact_input_cache_v1.py"),
    ),
    (
        "build.historical_typecheck_inputs", "source_match", "ARCHITECTURE.md:136-153",
        "two_historical_overlay_paths_match_immutable_reference_digests",
        ("ARCHITECTURE.md", "tools/owned-typecheck-install/build_inputs.sh",
         "tools/owned-typecheck-install/stage_typecheck_reference.py",
         "tools/owned-typecheck-install/historical_typescript_inputs.json.gz",
         "tools/owned-typecheck-install/historical-overlay/apps/web/app/layout.tsx",
         "tools/owned-typecheck-install/historical-overlay/apps/web/next.config.js"),
    ),
    (
        "worker.noshell.pinned_pdf_entrypoint", "source_match", "CONTRIBUTING.md:46",
        "one_direct_popen_uses_list_argv_and_standard_no_shell_default",
        ("CONTRIBUTING.md", "nico/comprehensive_final_report_process_worker_v1.py"),
    ),
    (
        "ownership.approved_mapping", "unknown", "proposed_qualification_prerequisite",
        "no_authoritative_component_ownership_mapping_verified", (),
    ),
)


def expected_receipt(repository: object, commit_sha: object, tree_sha: object) -> Readiness | None:
    """Return immutable reviewed facts only when the authorized snapshot identity matches."""
    if (type(repository) is not str or repository.casefold() != _REPO
            or commit_sha != _COMMIT or tree_sha != _TREE):
        return None
    obligations: list[Obligation] = []
    for name, state, rule, observation, paths in _ITEMS:
        obligations.append({
            "id": name,
            "state": "source_match" if state == "source_match" else "unknown",
            "rule_reference": rule,
            "observation": observation,
            "source_bindings": [{"path": path, "git_blob_sha": _PINS[path][0]} for path in paths],
        })
    return {
        "version": VERSION, "repository": repository,
        "commit_sha": _COMMIT, "tree_sha": _TREE,
        "score_effect": "none", "rubric_status": "unapproved",
        "scope": "reviewed_exact_source_only", "obligations": obligations,
    }


def reviewed_paths(repository: str, commit_sha: str, tree_sha: str) -> frozenset[str]:
    """Select only ten pin paths and the three candidate ownership paths."""
    if expected_receipt(repository, commit_sha, tree_sha) is None:
        return frozenset()
    return frozenset(_PINS) | frozenset(_OWNERSHIP_PATHS)


def from_collected_tree(repository: str, commit_sha: str, tree_sha: str,
                        inventory: object) -> Readiness | None:
    """Rebind reviewed facts to the existing collector's complete Git inventory."""
    receipt = expected_receipt(repository, commit_sha, tree_sha)
    if receipt is None or not isinstance(inventory, Mapping):
        return None
    if any(path in inventory for path in _OWNERSHIP_PATHS):
        return None
    for path, (sha, size) in _PINS.items():
        entry = inventory.get(path)
        if (not isinstance(entry, Mapping) or entry.get("type") != "blob"
                or entry.get("mode") != "100644" or entry.get("sha") != sha
                or type(entry.get("size")) is not int or entry["size"] != size):
            return None
    return receipt
