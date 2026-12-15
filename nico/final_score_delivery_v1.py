"""Read-only population gate for NEW Ordinary delivery, never for drafts or sealed readback."""
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID
from nico.ordinary_score_inputs import MARKER, validate_stage_projection
from nico.report_score_explanation import report_score_population, weighted_evidence_projection

_WEIGHTS = {
    "code_audit": 0.20, "dependency_health": 0.15, "secrets_review": 0.15,
    "static_analysis": 0.15, "ci_cd": 0.15, "architecture_debt": 0.15,
    "velocity_complexity": 0.05,
}
_SCOPE = ("run_id", "repository", "commit_sha", "evidence_ledger_id")
_ERROR = "ordinary_final_seven_controls_required"


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _scores(assessment, stages, identity):
    # The population validator deliberately supports historical unmarked rows.
    # A new delivery cannot opt into that fallback by dropping both proofs.
    _require(MARKER in assessment)
    validate_stage_projection(assessment, stages)
    _require(report_score_population(assessment, identity) == (7, 7))
    for group in ("score_contract", "evidence_coverage", "evidence_health_summary"):
        _require(assessment.get(group, {}).get("incomplete_analyzers", []) == [])
    scores = {}
    for section in assessment["sections"]:
        key = section["id"]
        value = section["presented_score"]
        _require(section.get("score_contract", {}).get("incomplete_analyzers", []) == [])
        _require(key in _WEIGHTS and key not in scores and type(value) is int and 0 <= value <= 100)
        _require(section.get("exclude_from_maturity", False) is False
                 and section.get("directly_scored", True) is True
                 and section.get("supplemental", False) is False)
        for alias in ("score", "source_score", "score_value", "technical_score", "presented"):
            if alias in ("score", "source_score") or alias in section:
                _require(type(section[alias]) is int and section[alias] == value)
        scores[key] = value
    _require(scores.keys() == _WEIGHTS.keys())
    return scores


def _ledger(rows, scores):
    _require(isinstance(rows, list) and len(rows) == 7)
    seen = set()
    for row in rows:
        key = row["section_id"]
        _require(key in scores and key not in seen and row["included"] is True
                 and type(row["technical_score"]) is int and row["technical_score"] == scores[key]
                 and type(row["weight"]) in (int, float) and row["weight"] == _WEIGHTS[key])
        seen.add(key)


def _edition(canonical, stages, identity, original, provider):
    _require(all(canonical["identity"][k] == identity[k] for k in (*_SCOPE, "customer_id", "project_id")))
    incomplete = canonical.get("incomplete_applicable_analyzers", 0)
    _require(type(incomplete) is int and incomplete == 0)
    assessment = canonical["assessment"]
    scores = _scores(assessment, stages, identity)
    _require(assessment[MARKER] == original[MARKER])
    # v51 may legitimately normalize static analysis for publication. Compare
    # that row across final editions, not to the preliminary provider number.
    _require(all(scores[k] == provider[k] for k in scores if k != "static_analysis"))
    _ledger(assessment["scoring_weights"], scores)
    # Both final editions must retain the reconciliation. For the independent
    # replay, select scoring_weights by omitting the key from a private copy.
    # A present null is a malformed ledger, never a selector.
    primary_assessment = dict(assessment)
    reconciliation = primary_assessment.pop("score_reconciliation")
    _ledger(reconciliation["rows"], scores)
    weighted = weighted_evidence_projection(assessment)
    _require(weighted and weighted["matches"] is True and len(weighted["rows"]) == 7)
    primary = weighted_evidence_projection(primary_assessment)
    # Compare normalized per-control inputs, including assurance states that
    # can share a factor and differences hidden by rounding the final totals.
    _require(primary and primary["matches"] is True and len(primary["rows"]) == 7
             and primary["weighted_controls"] == weighted["weighted_controls"])
    technical = assessment["technical_score"]
    adjusted = assessment["canonical_evidence_adjusted_score"]
    _require(type(technical) is int and type(adjusted) is int and 0 <= adjusted <= technical <= 100
             and technical == weighted["canonical_technical_score"]
             and adjusted == weighted["canonical_evidence_adjusted_score"]
             and type(assessment["evidence_adjusted_score"]) is int
             and assessment["evidence_adjusted_score"] == adjusted)
    return scores, technical, adjusted, weighted["weighted_controls"]


def require_final_seven_controls(record, *, canonical=None):
    """Require a protected, integrity-checked record and optionally its validated locale projection.

    Return the checked scorecard for comparison with the issued PDF. This is
    not recipient authorization or a substitute for scanner or PDF integrity.
    """
    try:
        identity, stages = record["identity"], record["stage_results"]
        scoring = stages["evidence_reconciliation_and_scoring"]
        final = stages[FINAL_REPORT_STAGE_ID]
        _require(all(stage["status"] == "complete" and all(stage[k] == identity[k] for k in _SCOPE)
                     for stage in (scoring, final)))
        snapshot = stages["immutable_repository_snapshot"]["snapshot"]
        _require(all(snapshot[k] == identity[k] for k in ("customer_id", "project_id")))
        _require(scoring["evidence"].get("incomplete_analyzers", []) == [])
        count = scoring["evidence"]["scored_sections"]
        _require(type(count) is int and count == 7)
        original = scoring["assessment"]
        provider = _scores(original, stages, identity)
        primary = final["report_package"]["json"]
        trusted = _edition(primary, stages, identity, original, provider)
        # Historical projections can retain a retired approval. Every *new*
        # final transition must also replay the provider ledger, including
        # the static-analysis reconciliation, under the current approval.
        from nico.ordinary_delivery_scores import delivery_scores

        scores = delivery_scores(record, primary, required=True)
        _require(scores is not None)
        if canonical is not None and canonical is not primary:
            _require(_edition(canonical, stages, identity, original, provider) == trusted)
            _require(delivery_scores(record, canonical, required=True) is not None)
        from nico.ordinary_first_party_policy_v1 import require_readback
        editions = (primary,) if canonical is None or canonical is primary else (primary, canonical)
        require_readback(record, *editions)
        return scores
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError(_ERROR) from None
