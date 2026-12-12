"""Private compatibility check for generated source-coverage export rows.

This adapter checks preservation only. It cannot grant trust, approval or
delivery, or verify that a compact/sealed PDF actually printed the rows.
"""
from dataclasses import dataclass

from nico.report_source_coverage_display_v1 import (
    source_coverage_fraction,
    source_coverage_percentage,
)
from nico.source_table_export_binding import (
    _bound_json,
    _encoded,
    validate_source_table_evidence,
)

_KEY = "verified_source_coverage_presentation_v1"
_BINDING = ("run_id", "repository", "commit_sha", "snapshot_tree_sha",
            "evidence_ledger_id", "customer_id", "project_id", "stage_id", "profile_sha256")


@dataclass(frozen=True)
class GeneratedCoverageExport:
    # Locally captured from verified authority, never hydrated from JSON.
    identity_values: tuple[str, ...]
    rows: tuple[tuple[str, str | int | float], ...]

    def payload(self):
        return {
            "schema": _KEY,
            "binding": dict(zip(_BINDING, self.identity_values, strict=True)),
            "title": "Bounded profile coverage",
            "columns": ["Measure", "Value"],
            "rows": [list(row) for row in self.rows],
        }


def capture_generated_coverage(verified_complexity, *, identity, stage_id, profile):
    """Capture from the private typed view before either locale is rendered."""
    if verified_complexity is None:
        return None
    from nico.verified_complexity_view_v1 import verified_coverage_rows

    if type(profile) is not dict:
        return None
    original = [
        ["Analyzed source files", profile.get("analyzed_source_files")],
        ["Excluded source files", profile.get("complexity_excluded_source_files")],
        ["Whole supported-source coverage (%)", source_coverage_percentage(
            profile, "observed_source_files", "whole_repository_coverage_percent")],
        ["Observed supported-source coverage fraction", source_coverage_fraction(
            profile, "observed_source_files")],
    ]
    rows = verified_coverage_rows(original, verified_complexity=verified_complexity,
                                  identity=identity, stage_id=stage_id, profile=profile)
    if rows is original:
        return None
    return GeneratedCoverageExport(
        tuple(getattr(verified_complexity, field) for field in _BINDING),
        tuple(tuple(row) for row in rows),
    )


def validate_generated_coverage_export(expected, package, *, expected_source_tables):
    """Compare an authority-captured projection with both bound JSON surfaces.

    Call after existing rendering and manifest finalization. Keep the expected
    projection and original source table commitments from before rendering.
    A PDF claim additionally needs an independently sourced physical readback.
    """
    receipt = validate_source_table_evidence(expected_source_tables, package)
    if expected is None:
        canonical = package.get("json") or {}
        if _KEY in canonical:
            raise ValueError("uncommissioned_generated_coverage_projection")
        if "canonical_json_sha256" in receipt:
            exported, _ = _bound_json(package, "canonical_json", "canonical_json_sha256")
            if _KEY in exported:
                raise ValueError("uncommissioned_generated_coverage_export")
        return receipt
    if type(expected) is not GeneratedCoverageExport or "canonical_json_sha256" not in receipt:
        raise ValueError("generated_coverage_manifest_binding_missing")
    exported, _ = _bound_json(package, "canonical_json", "canonical_json_sha256")
    bound = _encoded(expected.payload())
    for collection in (package.get("json"), exported):
        if type(collection) is not dict or _encoded(collection.get(_KEY)) != bound:
            raise ValueError("generated_coverage_canonical_projection_changed")
    return {**receipt, "generated_coverage_canonical_export_verified": True}
