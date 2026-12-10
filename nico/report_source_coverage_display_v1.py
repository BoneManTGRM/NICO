"""Validate presentation values without modifying retained source evidence."""
from collections.abc import Mapping
from typing import Any


def source_coverage_counts(coverage: Mapping[str, Any], denominator_key: str) -> tuple[int, int] | None:
    """Return the evidenced population for this denominator, including a known empty one."""
    if (coverage.get("inventory_complete") is not True
            or coverage.get("coverage_denominator_scope", "complete_source_inventory") != "complete_source_inventory"):
        return None
    analyzed = coverage.get("analyzed_source_files")
    denominator = coverage.get(denominator_key)
    if type(analyzed) is not int or type(denominator) is not int or not 0 <= analyzed <= denominator:
        return None
    eligible = coverage.get("eligible_source_files")
    observed = coverage.get("observed_source_files")
    if type(eligible) is int and (eligible < analyzed or (type(observed) is int and eligible > observed)):
        return None
    return analyzed, denominator


def source_sampling_partition(profiles: list[Mapping[str, Any]]) -> tuple[int, int] | None:
    """Return one corroborated sampled/unsampled split, never a guessed count."""
    partitions = set()
    for coverage in profiles:
        counts = source_coverage_counts(coverage, "eligible_source_files")
        observed = source_coverage_counts(coverage, "observed_source_files")
        sampled = coverage.get("sampled_eligible_source_files")
        unsampled = coverage.get("unsampled_eligible_source_files")
        if (counts is None or observed is None
                or type(sampled) is not int or type(unsampled) is not int
                or not counts[0] <= sampled <= counts[1]
                or sampled + unsampled != counts[1]):
            return None
        partitions.add((counts, observed, sampled, unsampled))
    if len(partitions) != 1:
        return None
    _, _, sampled, unsampled = partitions.pop()
    return sampled, unsampled


def source_coverage_fraction(coverage: Mapping[str, Any], denominator_key: str) -> str:
    counts = source_coverage_counts(coverage, denominator_key)
    if counts is None:
        return "Not verified"
    analyzed, denominator = counts
    if denominator == 0:
        return "Not applicable"
    return f"{analyzed} / {denominator}"


def source_coverage_percentage(
    coverage: Mapping[str, Any], denominator_key: str, stored_key: str,
) -> int | float | str:
    fraction = source_coverage_fraction(coverage, denominator_key)
    if fraction in {"Not applicable", "Not verified"}:
        return fraction
    stored = coverage.get(stored_key)
    expected = round(100 * coverage["analyzed_source_files"] / coverage[denominator_key], 2)
    return stored if type(stored) in (int, float) and stored == expected else "Not verified"
