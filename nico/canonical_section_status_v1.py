from __future__ import annotations

import hashlib
import json
from nico.report_json_copy import deepcopy
from typing import Any, Mapping

VERSION = "nico.canonical-section-status.v1"
_SCORE_BANDS = {"STRONG", "MODERATE", "WEAK", "CRITICAL"}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _numeric(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    score = int(round(value))
    if score < 0 or score > 100:
        raise ValueError(f"canonical score is outside the 0-100 range: {value}")
    return score


def score_band(value: Any) -> str:
    score = _numeric(value)
    if score is None:
        return "NOT_SCORED"
    if score >= 85:
        return "STRONG"
    if score >= 70:
        return "MODERATE"
    if score >= 50:
        return "WEAK"
    return "CRITICAL"


def scored_control_counts(assessment: Mapping[str, Any]) -> tuple[int, int] | None:
    """Use the same scored population on both covers and in parity receipts."""
    from nico.ordinary_score_inputs import MARKER, valid_score_population

    if not valid_score_population(assessment):
        return None
    ordinary = MARKER in assessment
    sections = assessment.get("sections")
    if not isinstance(sections, list) or not sections:
        return None
    # Some older scorecards predate the weighting ledger. When the ledger
    # exists, only explicitly included rows can provide scoring credit.
    weights = assessment.get("scoring_weights")
    included: dict[str, int | float] = {}
    if weights is not None:
        if not isinstance(weights, list):
            return None
        seen: set[str] = set()
        for row in weights:
            if not isinstance(row, Mapping):
                return None
            control = row.get("section_id")
            if not isinstance(control, str) or not control.strip() or control in seen:
                return None
            seen.add(control)
            if ordinary and (type(row.get("included")) is not bool
                             or (row["included"] is False and row.get("technical_score") is not None)):
                return None
            if row.get("included") is True:
                weight, score = row.get("weight"), row.get("technical_score")
                if type(weight) not in (int, float) or not weight > 0:
                    return None
                if type(score) not in (int, float) or not 0 <= score <= 100:
                    return None
                included[control] = score
    ids: set[str] = set()
    scored = 0
    for section in sections:
        if not isinstance(section, Mapping):
            return None
        control = section.get("id")
        if not isinstance(control, str) or not control.strip() or control in ids:
            return None
        ids.add(control)
        value = section.get("presented_score", section.get("score_value", section.get("score")))
        if ordinary:
            # A number in a scorecard cell must count in the same population.
            # Missing rows and fallback aliases cannot supply scoring credit.
            if ("presented_score" not in section or (value is not None and type(value) is not int)
                    or any(key in section and (type(section[key]) is not type(value) or section[key] != value)
                           for key in ("score", "source_score", "score_value"))
                    or (value is None) != (section.get("exclude_from_maturity") is True)):
                return None
        if (value is None or section.get("exclude_from_maturity") is True
                or section.get("directly_scored") is False or section.get("supplemental") is True
                or _text(section.get("score_status")).upper() in {"NOT_SCORED", "NOT SCORED", "SIN PUNTUACIÓN"}
                or weights is not None and control not in included):
            if ordinary and value is not None:
                return None
            continue
        if type(value) not in (int, float) or not 0 <= value <= 100:
            return None
        if weights is not None and value != included[control]:
            return None
        scored += 1
    if weights is not None and scored != len(included):
        return None  # An included weight must match one eligible section.
    if ordinary:
        contract = assessment.get("score_contract")
        ledger = contract.get("scored_population") if isinstance(contract, Mapping) else None
        excluded = [s["id"] for s in sections if s.get("exclude_from_maturity") is True]
        if (weights is not None and seen != ids or not isinstance(ledger, Mapping)
                or type(ledger.get("scored_section_count")) is not int
                or type(ledger.get("total_section_count")) is not int
                or ledger.get("scored_section_count") != scored
                or ledger.get("total_section_count") != len(ids)
                or ledger.get("excluded_section_ids") != excluded):
            return None
    return scored, len(ids)


def normalize_scored_sections(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """Give every numeric section one score band while preserving assurance limits.

    A section may have review-limited assurance and still carry a numeric evidence-bound
    score. The score band is the presentation status; assurance limitations remain in a
    separate field and are never converted into verified scanner evidence.
    """

    result = deepcopy(dict(assessment))
    normalized: list[dict[str, Any]] = []
    repaired = 0
    for raw in result.get("sections") or []:
        if not isinstance(raw, Mapping):
            continue
        section = deepcopy(dict(raw))
        score = _numeric(section.get("presented_score", section.get("score")))
        if score is not None:
            prior = _text(section.get("presented_status") or section.get("status")).upper()
            band = score_band(score)
            existing_assurance = _text(section.get("assurance_status")).casefold()
            review_limited = bool(
                "REVIEW_LIMITED" in prior
                or "NOT_SCORED" in prior
                or existing_assurance == "review_limited"
                or any(section.get("unavailable") or [])
            )
            if prior and prior not in _SCORE_BANDS:
                section.setdefault("source_assurance_status", prior.casefold())
            if prior != band or _text(section.get("status")).casefold() != band.casefold():
                repaired += 1
            section["score"] = score
            section["presented_score"] = score
            section["status"] = band.casefold()
            section["presented_status"] = band
            section["assurance_status"] = (
                "review_limited"
                if review_limited
                else existing_assurance or "evidence_bound"
            )
            section["score_status_consistent"] = True
        normalized.append(section)

    result["sections"] = normalized
    contract = deepcopy(dict(result.get("section_status_contract") or {}))
    contract.update(
        {
            "version": VERSION,
            "numeric_sections_use_score_bands": True,
            "assurance_status_is_separate": True,
            "scored_sections_never_labeled_not_scored": True,
            "score_clamping_forbidden": True,
            "sections_repaired": repaired,
        }
    )
    result["section_status_contract"] = contract
    return result


def normalize_report_package(package: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(package))
    canonical = deepcopy(dict(result.get("json") or {}))
    if canonical:
        canonical["assessment"] = normalize_scored_sections(
            canonical.get("assessment") if isinstance(canonical.get("assessment"), Mapping) else {}
        )
        pipeline = deepcopy(dict(canonical.get("v2_pipeline_contract") or {}))
        pipeline.update(
            {
                "canonical_section_status_version": VERSION,
                "scored_sections_never_labeled_not_scored": True,
                "section_assurance_separated_from_score_band": True,
                "score_clamping_forbidden": True,
            }
        )
        canonical["v2_pipeline_contract"] = pipeline
        result["json"] = canonical
    return result


def assessment_semantic_payload(assessment: Mapping[str, Any]) -> dict[str, Any]:
    maturity = assessment.get("maturity_signal") if isinstance(assessment.get("maturity_signal"), Mapping) else {}
    truth = assessment.get("comprehensive_score_truth") if isinstance(assessment.get("comprehensive_score_truth"), Mapping) else {}
    technical = next(
        (
            score
            for value in (
                truth.get("technical_score"),
                assessment.get("technical_score"),
                maturity.get("technical_score"),
                maturity.get("presented_score"),
                maturity.get("score"),
            )
            if (score := _numeric(value)) is not None
        ),
        None,
    )
    adjusted = next(
        (
            score
            for value in (
                truth.get("canonical_evidence_adjusted_score"),
                truth.get("evidence_adjusted_score"),
                assessment.get("canonical_evidence_adjusted_score"),
                assessment.get("evidence_adjusted_score"),
                maturity.get("canonical_evidence_adjusted_score"),
                maturity.get("evidence_adjusted_score"),
                technical,
            )
            if (score := _numeric(value)) is not None
        ),
        None,
    )

    sections = []
    for raw in assessment.get("sections") or []:
        if not isinstance(raw, Mapping):
            continue
        sections.append(
            {
                "id": _text(raw.get("id") or raw.get("label")).casefold(),
                "label": _text(raw.get("label") or raw.get("id")),
                "score": _numeric(raw.get("presented_score", raw.get("score"))),
                "status": _text(raw.get("presented_status") or raw.get("status")).upper(),
                "assurance_status": _text(raw.get("assurance_status")).casefold(),
            }
        )

    scanners = []
    for raw in assessment.get("scanner_execution_records") or []:
        if not isinstance(raw, Mapping):
            continue
        scanners.append(
            {
                "scanner_name": _text(raw.get("scanner_name") or raw.get("tool")).casefold().replace("_", "-"),
                "status": _text(raw.get("status") or raw.get("state")).casefold().replace("-", "_"),
                "completed": raw.get("completed") is True,
                "verified_complete": raw.get("verified_complete") is True,
                "findings_count": len(raw.get("findings") or []),
            }
        )

    return {
        "technical_score": technical,
        "evidence_adjusted_score": adjusted,
        "sections": sorted(sections, key=lambda item: (item["id"], item["label"])),
        "scanners": sorted(scanners, key=lambda item: item["scanner_name"]),
    }


def assessment_semantic_sha256(assessment: Mapping[str, Any]) -> str:
    payload = json.dumps(
        assessment_semantic_payload(assessment),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


__all__ = [
    "scored_control_counts",
    "VERSION",
    "assessment_semantic_payload",
    "assessment_semantic_sha256",
    "normalize_report_package",
    "normalize_scored_sections",
    "score_band",
]
