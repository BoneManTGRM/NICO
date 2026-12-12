"""Read-only presentation of explicitly supplied, internally consistent deductions."""
from collections.abc import Callable, Mapping

from nico.report_scanner_outcomes import outcomes

UNAVAILABLE = "Score deduction explanation unavailable: the retained score contract is missing, unsupported, or inconsistent."
UNSCORED_CONTROLS_TITLE = "Why these controls have no score"
_RUBRIC = "Scoring Architecture and Technical Debt requires an approved, calibrated rubric applied to verified measurements for this run and commit."
_MISSING = "Architecture and Technical Debt remains unscored until the required measurements are verified for this run and commit and an approved rubric is applied."
_CAPACITY = "Delivery Capacity requires an accepted Architecture score and CI workflow configuration tied to this commit. Activity counts provide context only."
LABELS_ES = {
    UNSCORED_CONTROLS_TITLE: "Por qué estos controles no tienen puntuación",
    _RUBRIC: "Para calificar Arquitectura y deuda técnica se requiere una rúbrica aprobada y calibrada que se aplique a mediciones verificadas para esta ejecución y este commit.",
    _MISSING: "Arquitectura y deuda técnica queda sin calificación hasta que se verifiquen las mediciones requeridas para esta ejecución y este commit y se aplique una rúbrica aprobada.",
    _CAPACITY: "La capacidad de entrega requiere una calificación de arquitectura aceptada y la configuración de los flujos de CI vinculada a este commit. Los recuentos de actividad solo aportan contexto.",
    UNAVAILABLE: "Explicación de deducciones no disponible: el contrato de puntuación conservado falta, no es compatible o es inconsistente.",
    "Technical-to-adjusted score explanation": "Explicación de la puntuación técnica a la ajustada",
    "Technical score": "Puntuación técnica",
    "Evidence-adjusted score": "Puntuación ajustada por evidencia",
    "Candidate-volume deduction": "Deducción por volumen de candidatos",
    "Missing raw-payload deduction": "Deducción por datos originales faltantes",
    "Incomplete-analyzer deduction": "Deducción por analizadores incompletos",
    "Other named deductions": "Otras deducciones identificadas",
    "Retained formula": "Fórmula conservada",
    "Score calculation with zero floor": "Cálculo de puntuación con límite inferior de cero",
    "Deductions exceed the technical score; the adjusted score is floored at zero.": "Las deducciones superan la puntuación técnica; la puntuación ajustada tiene un límite inferior de cero.",
    "Incomplete analyzers recorded by the contract": "Analizadores incompletos registrados en el contrato",
    "Failed or timed-out analyzers in verified execution records": "Analizadores fallidos o con tiempo agotado en los registros de ejecución verificados",
    "Analyzer names unavailable in the retained contract": "Nombres de analizadores no disponibles en el contrato conservado",
}


def score_explanation(assessment: Mapping, localize: Callable[[str], str] = lambda s: s) -> list[str]:
    """Never repair scores, synthesize missing penalties, or infer weighting."""
    unavailable = [localize(UNAVAILABLE)]
    contract = assessment.get("score_contract")
    if not isinstance(contract, Mapping):
        return unavailable
    model = contract.get("scoring_model_version")
    fields = [("missing_raw_payload_penalty", "Missing raw-payload deduction"),
              ("incomplete_analyzer_penalty", "Incomplete-analyzer deduction")]
    if model == "technical-minus-named-assurance-deductions.v1":
        fields.insert(0, ("candidate_volume_penalty", "Candidate-volume deduction"))
    elif model != "technical-minus-evidence-completeness-deductions.v1":
        return unavailable
    technical, adjusted = contract.get("technical_score"), contract.get("evidence_adjusted_score")
    if any(type(v) is not int or not 0 <= v <= 100 for v in (technical, adjusted)):
        return unavailable
    penalties = [contract.get(key) for key, _ in fields]
    if any(type(v) is not int or v < 0 for v in penalties):
        return unavailable
    others = contract.get("other_assurance_penalties", {})
    if not isinstance(others, Mapping) or any(not isinstance(k, str) or not k.strip()
            or type(v) is not int or v < 0 for k, v in others.items()):
        return unavailable
    if model == "technical-minus-named-assurance-deductions.v1":
        if "other_assurance_penalties" not in contract:
            return unavailable
        penalties.append(sum(others.values()))
        if (type(contract.get("other_assurance_penalty_total", penalties[-1])) is not int
                or contract.get("other_assurance_penalty_total", penalties[-1]) != penalties[-1]):
            return unavailable
    elif (others or type(contract.get("candidate_volume_penalty", 0)) is not int
          or contract.get("candidate_volume_penalty", 0) != 0):
        return unavailable
    total = sum(penalties)
    if (max(0, technical - total) != adjusted
            or type(contract.get("assurance_penalty")) is not int
            or contract.get("assurance_penalty") != total):
        return unavailable
    formula = " - ".join(map(str, [technical, *penalties])) + f" = {adjusted}"
    if contract.get("score_formula") != formula:
        return unavailable
    maturity = assessment.get("maturity_signal", {})
    if not isinstance(maturity, Mapping):
        return unavailable
    for obj, keys, expected in (
        (assessment, ("technical_score", "canonical_technical_score"), technical),
        (assessment, ("evidence_adjusted_score", "canonical_evidence_adjusted_score"), adjusted),
        (maturity, ("score", "presented_score", "technical_score"), technical),
        (maturity, ("evidence_readiness_score", "evidence_adjusted_score", "canonical_evidence_adjusted_score"), adjusted),
    ):
        if any(key in obj and (type(obj[key]) is not int or obj[key] != expected) for key in keys):
            return unavailable
    lines = [f'{localize("Technical score")}: {technical}/100']
    lines += [f"{localize(label)}: {contract[key]}" for key, label in fields]
    if model == "technical-minus-named-assurance-deductions.v1":
        lines.append(f'{localize("Other named deductions")}: {sum(others.values())}')
        lines += [f"{key}: {value}" for key, value in others.items()]
    if contract["incomplete_analyzer_penalty"]:
        names = contract.get("incomplete_analyzers")
        if isinstance(names, list) and names and all(isinstance(n, str) and n.strip() for n in names):
            lines.append(f'{localize("Incomplete analyzers recorded by the contract")}: {", ".join(names)}')
        else:
            groups = outcomes(assessment)
            failed = (groups["failed"] + groups["timed_out"]) if groups else []
            if failed:
                # Name the independent execution evidence, not an inferred penalty allocation.
                lines.append(f'{localize("Failed or timed-out analyzers in verified execution records")}: {", ".join(failed)}')
            else:
                lines.append(localize("Analyzer names unavailable in the retained contract"))
    if total > technical:
        # Validate the retained legacy formula above unchanged, but do not present
        # its clamped result as ordinary subtraction (which would be negative).
        subtraction = " - ".join(map(str, [technical, *penalties]))
        lines += [f'{localize("Score calculation with zero floor")}: max(0, {subtraction}) = {adjusted}',
                  localize("Deductions exceed the technical score; the adjusted score is floored at zero.")]
    else:
        lines.append(f'{localize("Retained formula")}: {formula}')
    lines.append(f'{localize("Evidence-adjusted score")}: {adjusted}/100')
    return lines


def _explicitly_unscored(section: Mapping) -> bool:
    return (
        section.get("score_status") in ("NOT_SCORED", "NOT SCORED", "SIN PUNTUACIÓN")
        and "score_value" in section
        and all(section.get(field) is None
                for field in ("source_score", "presented_score", "score_value", "score"))
    )


def unscored_control_notes(
    assessment: Mapping, localize: Callable[[str], str] = lambda s: s,
) -> list[str]:
    """Explain only explicitly unscored rows with the reviewed score contracts."""
    sections = assessment.get("sections")
    if not isinstance(sections, list):
        return []
    selected: dict[str, Mapping] = {}
    for section in sections:
        if not isinstance(section, Mapping):
            continue
        identifier = section.get("id")
        if identifier not in ("architecture_debt", "velocity_complexity"):
            continue
        if identifier in selected:
            return []  # Conflicting row identities are not explanatory evidence.
        selected[identifier] = section
    notes = []
    architecture = selected.get("architecture_debt", {})
    source = architecture.get("score_input_provenance")
    architecture_unscored = (
        _explicitly_unscored(architecture)
        and isinstance(source, Mapping)
        and source.get("version") == "nico.architecture-score-input.v1"
        and source.get("status") == "not_scored"
        and "accepted_score" in source
        and source["accepted_score"] is None
    )
    if architecture_unscored:
        reason = source.get("reason")
        if reason == "score_rubric_unverified":
            notes.append(localize(_RUBRIC))
        elif reason in ("measured_score_missing", "measured_score_invalid", "score_input_identity_unproven"):
            notes.append(localize(_MISSING))

    delivery = selected.get("velocity_complexity", {})
    contract = delivery.get("score_contract")
    if (_explicitly_unscored(delivery)
            and isinstance(contract, Mapping)
            and contract.get("version") == "nico.immutable-delivery-capacity.v1"
            and contract.get("mutable_activity_affects_technical_score") is False):
        if architecture_unscored:
            notes.append(localize(_CAPACITY))
    return notes
