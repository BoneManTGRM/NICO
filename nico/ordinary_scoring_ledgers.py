"""Keep the native completeness calculation separate from weighted publication."""
from collections.abc import Mapping

from nico.ordinary_score_inputs import MARKER, _CONTROLS, _digest, _hash, _score

LEDGER = "ordinary_provider_ledger"
_MODEL = "technical-minus-evidence-completeness-deductions.v1"


def publication_scoring_stage(stages: Mapping) -> dict:
    """Project the same pre-report evidence for V2 publication and independent readback."""
    from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
    from nico.comprehensive_report_truth_v53 import prepare_report_stage_results
    from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID

    prior = COMPREHENSIVE_STAGES[:COMPREHENSIVE_STAGES.index(FINAL_REPORT_STAGE_ID)]
    inputs = {key: stages[key] for key in prior if key in stages}
    key = "evidence_reconciliation_and_scoring"
    projected = prepare_report_stage_results(inputs)[key]
    # Carry the publication totals into the stage summary as well as the
    # scorecard. Keep the provider ledger and original execution evidence.
    aliases = {name: projected[name] for name in (
        "technical_score", "canonical_technical_score",
        "evidence_adjusted_score", "canonical_evidence_adjusted_score",
    )}
    original = inputs[key]
    return {
        **original, **aliases,
        "assessment": {**projected["assessment"], **aliases},
        "evidence": {**(original.get("evidence") or {}), **aliases},
    }


def retain_provider_ledger(assessment):
    """Run once at the native provider, before report-specific scanner reconciliation."""
    if MARKER not in assessment:
        return
    contract = assessment["score_contract"]
    rows = assessment["sections"]
    # Commit to the original control inputs before localization or prose cleanup.
    # Do not add evidence text, scanner payloads or source to the ledger.
    assessment[LEDGER] = {
        "version": "nico.ordinary-provider-ledger.v1",
        "inputs_sha256": assessment[MARKER]["inputs_sha256"],
        "scores": {row["id"]: row["presented_score"] for row in rows},
        "control_sha256": {row["id"]: _digest(row) for row in rows},
        "scanner_sha256": assessment["canonical_scanner_finding_register"]["canonical_digest_sha256"],
        "mean": contract["technical_score"],
        "payload": contract["missing_raw_payload_penalty"],
        "execution": contract["incomplete_analyzer_penalty"],
        "after_deductions": contract["evidence_adjusted_score"],
    }


def valid_provider_ledger(assessment: Mapping) -> bool:
    """Recompute native arithmetic even when report aliases now show weighted totals."""
    try:
        ledger = assessment[LEDGER]
        contract = assessment["score_contract"]
        scores, pins = ledger["scores"], ledger["control_sha256"]
        payload, execution = ledger["payload"], ledger["execution"]
        if (ledger["version"] != "nico.ordinary-provider-ledger.v1"
                or ledger["inputs_sha256"] != assessment[MARKER]["inputs_sha256"]
                or not _hash(ledger["scanner_sha256"]) or ledger["scanner_sha256"] !=
                    assessment["canonical_scanner_finding_register"]["canonical_digest_sha256"]
                or contract["scoring_model_version"] != _MODEL
                or not isinstance(scores, Mapping) or not isinstance(pins, Mapping)
                or set(scores) != _CONTROLS or set(pins) != _CONTROLS
                or not all(_hash(value) for value in pins.values())
                or any(not _score(v) for v in (ledger["mean"], ledger["after_deductions"], payload, execution))
                or payload != contract["missing_raw_payload_penalty"]
                or execution != contract["incomplete_analyzer_penalty"]
                or payload + execution != contract["evidence_completeness_penalty"]
                or contract["candidate_volume_penalty"] != 0):
            return False
        # v58 explicitly projects the published weighted delta into this alias.
        # Its original named deductions must remain separately reproducible.
        if contract.get("canonical_score_reconciled") is True:
            technical, adjusted = assessment["technical_score"], assessment["canonical_evidence_adjusted_score"]
            if (contract["technical_score"] != technical or contract["evidence_adjusted_score"] != adjusted
                    or contract["assurance_penalty"] != max(0, technical - adjusted)
                    or contract.get("pre_reconciliation_assurance_penalty", payload + execution) != payload + execution):
                return False
        elif contract["assurance_penalty"] != payload + execution:
            return False
        included = [v for v in scores.values() if v is not None]
        if not included or not all(_score(v) for v in included):
            return False
        mean = round(sum(included) / len(included))
        after = max(0, mean - payload - execution)
        formula = f"{mean} - {payload} - {execution} = {after}"
        return (mean == ledger["mean"] and after == ledger["after_deductions"]
                and all(source.get("score_formula", formula) == formula for source in (assessment, contract))
                and all(scores[row["id"]] == row["presented_score"] for row in assessment["sections"]
                        if row["id"] != "static_analysis"))
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False


# The Spanish presentation pass can translate both v51 labels and v1 states.
# Resolve only known translations. v54 defaults unknown labels to unavailable,
# which would otherwise turn missing evidence into a valid-looking factor.
_ASSURANCE_ES = {
    "verificada": "verified", "verificado": "verified",
    "completada": "complete", "completo": "complete",
    "parcial": "partial", "revisión limitada": "review_limited",
    "bloqueada": "blocked", "bloqueado": "blocked", "no disponible": "unavailable",
}


def _weighted_assurance(row: Mapping, section: Mapping) -> tuple[str, float]:
    from nico.comprehensive_scoring_manifest_v54 import assurance_factor

    def state(value):
        key = value.strip().casefold()
        key = _ASSURANCE_ES.get(key, key)
        status, factor = assurance_factor(key)
        if factor is None or (status == "unavailable" and key != status):
            raise ValueError("ordinary_weight_assurance_unknown")
        return status, factor

    # v1 retains the scoring state separately. Score-band presentation can
    # later change assurance_status to review_limited without rescoring.
    source = "evidence_completeness_status" if "evidence_completeness_status" in section else "assurance_status"
    states = {state(row[key]) for key in ("assurance_status", "assurance", "assurance_label") if key in row}
    if (len(states) != 1 or source not in section or state(section[source]) not in states
            or ("assurance_label" in section and state(section["assurance_label"]) not in states)):
        raise ValueError("ordinary_weight_assurance_mismatch")
    status, factor = states.pop()
    explicit = row.get("assurance_factor", factor)
    if type(explicit) not in (float, int) or explicit != factor or not 0 <= factor <= 1:
        raise ValueError("ordinary_weight_factor_invalid")
    return status, factor


def validated_weighted_rows(assessment: Mapping) -> list[dict]:
    """Bind both retained ledgers to the scorecard before v54 rounds either total."""
    from nico.canonical_section_status_v1 import scored_control_counts
    from nico.comprehensive_report_scanner_scoring_v51 import SECTION_WEIGHTS

    if scored_control_counts(assessment) is None:
        raise ValueError("ordinary_weight_population_mismatch")
    sections = {section["id"]: section for section in assessment["sections"]}

    def project(rows):
        values = {}
        if not isinstance(rows, list):
            raise ValueError("ordinary_weight_rows_missing")
        for row in rows:
            key = row["section_id"]
            section = sections[key]
            included, score, weight = row["included"], row["technical_score"], row["weight"]
            if (key in values or included is not (section["presented_score"] is not None)
                    or score != section["presented_score"] or (included and not _score(score))
                    or weight != SECTION_WEIGHTS[key] or not weight > 0
                    or (not included and row.get("assurance_factor") is not None)):
                raise ValueError("ordinary_weight_population_mismatch")
            contribution = round(score * weight, 2) if included else None
            if (("weight_percent" in row and row["weight_percent"] != round(weight * 100))
                    or type(row.get("weighted_contribution")) is bool
                    or row.get("weighted_contribution", contribution) != contribution):
                raise ValueError("ordinary_weight_contribution_mismatch")
            status, factor = _weighted_assurance(row, section) if included else (None, None)
            values[key] = dict(section_id=key, included=included, technical_score=score,
                               weight=weight, assurance_status=status, assurance_factor=factor)
        if values.keys() != _CONTROLS:
            raise ValueError("ordinary_weight_population_mismatch")
        return values

    weights = project(assessment["scoring_weights"])
    if "score_reconciliation" in assessment:
        reconciliation = assessment["score_reconciliation"]
        reconciled = project(reconciliation["rows"])
        total = round(sum(row["weight"] for row in weights.values() if row["included"]), 6)
        if (reconciled != weights
                or reconciliation["technical_score"] != assessment["technical_score"]
                or reconciliation["canonical_evidence_adjusted_score"] != assessment["canonical_evidence_adjusted_score"]
                or type(reconciliation["included_weight_total"]) not in (int, float)
                or reconciliation["included_weight_total"] != total):
            raise ValueError("ordinary_weight_reconciliation_mismatch")
        # Keep v54's order of floating-point operations at rounding boundaries.
        return list(reconciled.values())
    return list(weights.values())
