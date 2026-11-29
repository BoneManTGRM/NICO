from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Mapping

VERSION = "nico.review-workload-truth.v1"

_RESOLVED_STATES = frozenset(
    {
        "accepted",
        "approved",
        "closed",
        "excluded",
        "false_positive",
        "fixed",
        "non_actionable",
        "remediated",
        "resolved",
        "risk_accepted",
        "verified_fixed",
    }
)


def _integer(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _token(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _finding_register(
    canonical: Mapping[str, Any],
    supplied: Mapping[str, Any] | None,
) -> Mapping[str, Any]:
    if isinstance(supplied, Mapping):
        return supplied
    direct = canonical.get("client_finding_remediation_register")
    if isinstance(direct, Mapping):
        return direct
    assessment = _mapping(canonical.get("assessment"))
    nested = assessment.get("client_finding_remediation_register")
    return nested if isinstance(nested, Mapping) else {}


def _is_exact_source(item: Mapping[str, Any]) -> bool:
    path = str(item.get("path") or item.get("file_path") or item.get("source_path") or "").strip()
    location = str(item.get("location") or "").strip()
    return bool(path or location)


def _is_unresolved(item: Mapping[str, Any]) -> bool:
    if item.get("client_actionable") is False:
        return False
    states = {
        _token(item.get(key))
        for key in (
            "status",
            "disposition",
            "review_status",
            "human_review_status",
            "remediation_status",
        )
        if item.get(key) not in (None, "")
    }
    return not bool(states & _RESOLVED_STATES)


def _is_scanner_derived(item: Mapping[str, Any]) -> bool:
    sources = {
        _token(item.get("record_source")),
        *(_token(value) for value in item.get("record_sources") or []),
    }
    return "scanner_finding" in sources and "canonical_finding" not in sources


def exact_source_review_findings(
    canonical: Mapping[str, Any],
    *,
    finding_register: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    register = _finding_register(canonical, finding_register)
    raw = register.get("code_findings")
    if not isinstance(raw, list):
        raw = canonical.get("canonical_findings")
    if not isinstance(raw, list):
        raw = []

    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for value in raw:
        if (
            not isinstance(value, Mapping)
            or _is_scanner_derived(value)
            or not _is_exact_source(value)
            or not _is_unresolved(value)
        ):
            continue
        item = deepcopy(dict(value))
        identity = (
            str(item.get("finding_id") or item.get("id") or "").strip().casefold(),
            str(item.get("path") or item.get("file_path") or item.get("source_path") or "").strip().casefold(),
            str(item.get("line") or item.get("start_line") or "").strip(),
            str(item.get("title") or item.get("decision_title") or "").strip().casefold(),
        )
        if identity in seen:
            continue
        seen.add(identity)
        findings.append(item)
    return findings


def operational_review_findings(
    canonical: Mapping[str, Any],
    *,
    finding_register: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    register = _finding_register(canonical, finding_register)
    raw = register.get("operational_findings")
    if not isinstance(raw, list):
        raw = canonical.get("operational_findings")
    if not isinstance(raw, list):
        raw = []

    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for value in raw:
        if (
            not isinstance(value, Mapping)
            or _is_scanner_derived(value)
            or not _is_unresolved(value)
        ):
            continue
        item = deepcopy(dict(value))
        identity = (
            str(item.get("finding_id") or item.get("id") or "").strip().casefold(),
            str(item.get("title") or item.get("decision_title") or "").strip().casefold(),
        )
        if identity in seen:
            continue
        seen.add(identity)
        findings.append(item)
    return findings


def _candidate_work_units(
    canonical: Mapping[str, Any],
    candidate_register: Mapping[str, Any] | None,
) -> int:
    assessment = _mapping(canonical.get("assessment"))
    register_candidates = (
        candidate_register,
        canonical.get("canonical_scanner_finding_register"),
        assessment.get("canonical_scanner_finding_register"),
    )
    for register in register_candidates:
        if not isinstance(register, Mapping):
            continue
        triage = _mapping(register.get("technical_triage"))
        workload = _mapping(triage.get("workload_metrics"))
        if "human_review_work_units" in triage:
            return _integer(triage.get("human_review_work_units"))
        if "human_review_work_units" in workload:
            return _integer(workload.get("human_review_work_units"))

    for owner in (canonical, assessment):
        triage = _mapping(owner.get("technical_triage"))
        workload = _mapping(triage.get("workload_metrics"))
        if "human_review_work_units" in triage:
            return _integer(triage.get("human_review_work_units"))
        if "human_review_work_units" in workload:
            return _integer(workload.get("human_review_work_units"))
    return 0


def review_workload_summary(
    canonical: Mapping[str, Any],
    *,
    candidate_register: Mapping[str, Any] | None = None,
    finding_register: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    scanner_units = _candidate_work_units(canonical, candidate_register)
    exact_findings = exact_source_review_findings(
        canonical,
        finding_register=finding_register,
    )
    operational_findings = operational_review_findings(
        canonical,
        finding_register=finding_register,
    )
    exact_units = len(exact_findings)
    operational_units = len(operational_findings)
    total_units = scanner_units + exact_units + operational_units
    return {
        "version": VERSION,
        "scanner_candidate_review_work_units": scanner_units,
        "exact_source_review_work_units": exact_units,
        "operational_context_review_work_units": operational_units,
        "total_unresolved_human_review_work_units": total_units,
        "operator_attention_required": total_units > 0,
        "exact_source_review_findings": exact_findings,
        "operational_context_review_findings": operational_findings,
    }


_WORK_COUNTS = (
    "scanner_candidate_review_work_units", "exact_source_review_work_units",
    "operational_context_review_work_units", "total_unresolved_human_review_work_units",
)

_STATE_FIELDS = ("status", "disposition", "review_status", "human_review_status", "remediation_status")


def _count_matches(source, field, value):
    count = source.get(field)
    return type(count) is int and count == value


def _valid_review_row(row):
    if not isinstance(row, Mapping):
        return False
    sources = row.get("record_sources", [])
    if not isinstance(sources, list) or any(type(source) is not str for source in sources):
        return False
    states = set()
    for key in _STATE_FIELDS:
        value = row.get(key)
        if value is not None:
            if type(value) is not str:
                return False
            if value:
                states.add(_token(value))
    open_states = {"open", "pending", "review_required", "needs_review", "unresolved", "in_progress"}
    return not (states & _RESOLVED_STATES and states & open_states)


def _scanner_work_count(register):
    if not isinstance(register, Mapping):
        return None
    rows = register.get("findings")
    if not isinstance(rows, list) or not _count_matches(register, "candidate_record_count", len(rows)):
        return None
    from nico.candidate_phase1_workload_refinement_v1 import _HUMAN_ROUTES
    from nico.candidate_technical_triage_v1 import _ROUTING_CLASSES

    individual = 0
    grouped = set()
    for row in rows:
        if not isinstance(row, Mapping):
            return None
        route = row.get("review_routing_class")
        if type(route) is not str or route not in _ROUTING_CLASSES:
            return None
        if route in _HUMAN_ROUTES:
            if row.get("grouped_review_eligible") is True:
                cluster = row.get("cluster_id")
                if type(cluster) is not str or not cluster:
                    return None
                grouped.add(cluster)
            else:
                individual += 1
    expected = individual + len(grouped)
    triage = register.get("technical_triage")
    if not isinstance(triage, Mapping):
        return None
    for source in (triage, triage.get("workload_metrics", triage)):
        if not isinstance(source, Mapping) or not _count_matches(source, "human_review_work_units", expected):
            return None
        for field, count in (("individual_human_review_record_count", individual),
                             ("grouped_review_cluster_count", len(grouped)), ("technical_triage_pending", 0)):
            if field in source and not _count_matches(source, field, count):
                return None
        if expected == 0:
            for field in ("candidates_requiring_individual_human_attention", "grouped_human_review_candidate_count"):
                if field in source and not _count_matches(source, field, 0):
                    return None
    return expected


def _finding_work_counts(register, scanner_rows):
    if not isinstance(register, Mapping) or not isinstance(register.get("summary"), Mapping):
        return None
    summary = register["summary"]
    counts = []
    for group, count in (("code_findings", "exact_source_code_finding_count"),
                         ("operational_findings", "operational_or_context_finding_count")):
        rows = register.get(group)
        if not isinstance(rows, list) or not _count_matches(summary, count, len(rows)):
            return None
        if any(not _valid_review_row(row) or (group == "code_findings" and not _is_exact_source(row))
               for row in rows):
            return None
        # The display queue excludes scanner-derived rows to avoid double
        # counting. Issuance requires an actual corresponding scanner record.
        for row in rows:
            if _is_unresolved(row) and _is_scanner_derived(row):
                aliases = row.get("finding_aliases", [])
                if not isinstance(aliases, list):
                    return None
                identities = [row.get("finding_id"), row.get("candidate_id"), *aliases]
                if not any(type(key) is str and key in scanner_rows for key in identities):
                    return None
        counts.append(len(rows))
    total = sum(counts)
    if not _count_matches(summary, "decision_finding_count", total):
        return None
    if any(key in summary and not _count_matches(summary, key, total)
           for key in ("canonical_finding_count", "finding_register_count")):
        return None
    return (counts, len(exact_source_review_findings({}, finding_register=register)),
            len(operational_review_findings({}, finding_register=register)))


def canonical_review_work_counts(canonical):
    """Measure work only when the immutable report explicitly accounts for each population."""
    if not isinstance(canonical, Mapping) or not isinstance(canonical.get("assessment"), Mapping):
        return None
    assessment = canonical["assessment"]
    scanner_register = assessment.get("canonical_scanner_finding_register")
    scanner = _scanner_work_count(scanner_register)
    if scanner is None:
        return None
    scanner_rows = {row[key] for row in scanner_register["findings"] for key in ("finding_id", "candidate_id")
                    if type(row.get(key)) is str and row[key]}
    register = _finding_register(canonical, None)
    finding_counts = _finding_work_counts(register, scanner_rows)
    if finding_counts is None:
        return None
    (code_rows, operational_rows), exact, operational = finding_counts
    counts = dict(zip(_WORK_COUNTS, (scanner, exact, operational, scanner + exact + operational)))
    for owner in (canonical, assessment):
        other_scanner = owner.get("canonical_scanner_finding_register", scanner_register)
        if other_scanner is not scanner_register and _scanner_work_count(other_scanner) != scanner:
            return None
        other_register = owner.get("client_finding_remediation_register", register)
        if other_register is not register and _finding_work_counts(other_register, scanner_rows) != finding_counts:
            return None
        if "technical_triage" in owner:
            triage = owner["technical_triage"]
            if not isinstance(triage, Mapping):
                return None
            for source in (triage, triage.get("workload_metrics", triage)):
                if not isinstance(source, Mapping) or not _count_matches(source, "human_review_work_units", scanner):
                    return None
        for field, count in (("exact_source_finding_count", code_rows), ("operational_finding_count", operational_rows),
                             ("canonical_finding_count", code_rows + operational_rows)):
            if field in owner and not _count_matches(owner, field, count):
                return None
        for key, size, work in (("canonical_findings", code_rows + operational_rows, exact + operational),
                                ("operational_findings", operational_rows, operational)):
            if key in owner:
                rows = owner[key]
                if not isinstance(rows, list) or len(rows) != size or any(not _valid_review_row(row) for row in rows):
                    return None
                if work == 0 and any(_is_unresolved(row) and not _is_scanner_derived(row) for row in rows):
                    return None
    for source in (canonical, assessment, register["summary"]):
        if any(field in source and not _count_matches(source, field, value) for field, value in counts.items()):
            return None
    return counts


def verified_zero_review_work(canonical, retained):
    if not isinstance(retained, Mapping) or not all(_count_matches(retained, field, 0) for field in _WORK_COUNTS):
        return False
    return canonical_review_work_counts(canonical) == {field: 0 for field in _WORK_COUNTS}


def report_review_workload_display(
    canonical: Mapping[str, Any],
    *,
    spanish: bool,
    finding_register: Mapping[str, Any] | None = None,
) -> dict[str, int | str]:
    """Presentation only: never convert an unverified scanner count into zero."""
    assessment = _mapping(canonical.get("assessment"))
    owners = (
        _mapping(canonical.get("canonical_scanner_finding_register")),
        _mapping(assessment.get("canonical_scanner_finding_register")),
        canonical,
        assessment,
    )
    counts = set()
    for owner in owners:
        triage = _mapping(owner.get("technical_triage"))
        for source in (triage, _mapping(triage.get("workload_metrics"))):
            value = source.get("human_review_work_units")
            if type(value) is int and value >= 0:
                counts.add(value)
    exact = len(exact_source_review_findings(canonical, finding_register=finding_register))
    operational = len(operational_review_findings(canonical, finding_register=finding_register))
    unavailable = "no disponible" if spanish else "unavailable"
    scanner = next(iter(counts)) if len(counts) == 1 else None
    return {
        "scanner_candidate_review_work_units": scanner if scanner is not None else unavailable,
        "exact_source_review_work_units": exact,
        "operational_context_review_work_units": operational,
        "total_unresolved_human_review_work_units": (
            scanner + exact + operational if scanner is not None else unavailable
        ),
    }


__all__ = [
    "VERSION",
    "exact_source_review_findings",
    "operational_review_findings",
    "review_workload_summary",
    "report_review_workload_display",
]
