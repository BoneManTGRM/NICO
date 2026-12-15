"""Private static witnesses for the pinned /start-job branch.

The trusted caller establishes enrollment and supplies an authorized local
object store and independent inventory commitment. Exact source matches say
nothing about execution or the identity of a run produced at runtime.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from scripts import ordinary_architecture_origins as origins

if TYPE_CHECKING:
    from nico.exact_source_python_measurement_v1 import RunBinding

# Reviewed at 9ae1456b48ef78b20a8a025355503c1c3565de36. Policy is fixed here.
# An assessed document can corroborate that review, never change the rule.
POLICY_SHA256 = "b69531b3ca8b1e45d2fb06e8a2fba572549b80b39e9d4601f594e393d5bfdb63"
_REVIEWED = {
    "source_rule": ("ARCHITECTURE.md", POLICY_SHA256, ("80-84", "127-134", "280-286")),
    # Reject malformed, repeated, zero or run-bound pins before redirecting.
    "source_redirect": (
        "apps/web/app/start-job/page.tsx",
        "4422d2d70ab6d34a8e68346d4b7e6c3b372766daba61f38b2735452eac395b6b",
        ("1-16",),
    ),
    # A fresh URL suppresses restoration. Writing the reservation keeps the pin.
    "source_fresh": (
        "apps/web/app/assessment/assessmentRunPersistence.ts",
        "6c23dd003d217883dd77c8c7fedeffc875a03952db20bdae87c7920e408b8680",
        ("28-29", "105-116", "191-211"),
    ),
    # The Comprehensive POST helper checks conflicts and uses the bound body.
    "source_intake": (
        "apps/web/app/assessment/assessmentRunRequests.ts",
        "81b253b2f576f9372313b696f19a2ffa901ada6cf81a69ccdba1727efb48ad72",
        ("24-25", "125-183", "256-264", "303-308"),
    ),
}
PREDICATES = tuple(_REVIEWED)
LOCATIONS = {
    key: [f"{path}:{span}" for span in spans] for key, (path, _, spans) in _REVIEWED.items()
}


def observe_source(repo: Path, binding: RunBinding, inventory_sha256: str) -> dict:
    """Read only the four regular Git members from the bound commit and tree."""
    def unavailable(status, reason):
        return {key: {"status": status, "reason": reason} for key in PREDICATES}

    if not binding.repository.isascii() or binding.repository.lower() != "bonemantgrm/nico":
        return unavailable("missing", "source_outside_scope")
    try:
        inventory = origins.read_inventory(repo, binding.commit_sha, binding.snapshot_tree_sha)
    except (OSError, ValueError):
        return unavailable("missing", "source_inventory_unverified")
    if origins.inventory_digest(inventory) != inventory_sha256:
        return unavailable("failed", "source_inventory_mismatch")

    facts = {}
    for key, (path, expected, _) in _REVIEWED.items():
        try:
            members = dict(origins.read_members(repo, inventory, {path}, max_bytes=128 * 1024))
            digest = sha256(members[path]).hexdigest()
        except (KeyError, OSError, ValueError):
            facts[key] = {"status": "missing", "reason": "source_member_unverified"}
            continue
        if digest == expected:
            facts[key] = {"status": "verified", "reason": "reviewed_source_match", "sha256": digest}
        else:
            facts[key] = {"status": "missing", "reason": "source_review_required", "sha256": digest}
    return facts
