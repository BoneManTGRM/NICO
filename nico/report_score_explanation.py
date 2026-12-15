"""Read-only presentation of explicitly supplied, internally consistent deductions."""
from collections.abc import Callable, Mapping

from nico.ordinary_score_inputs import MARKER, REASONS, valid_score_population
from nico.report_scanner_outcomes import outcomes

UNAVAILABLE = "Score deduction explanation unavailable: the retained score contract is missing, unsupported, or inconsistent."
UNSCORED_CONTROLS_TITLE = "Why these controls have no score"
_WEIGHTED = "Each control score is multiplied by its assurance factor before taking the weighted average. Named deductions are separate from this calculation."
_WEIGHTED_UNAVAILABLE = "The retained control weights and assurance factors could not verify the displayed scores."
_RUBRIC = "Scoring Architecture and Technical Debt requires an approved, calibrated rubric applied to verified measurements for this run and commit."
_MISSING = "Architecture and Technical Debt remains unscored until the required measurements are verified for this run and commit and an approved rubric is applied."
_CAPACITY = "Delivery Capacity requires an accepted Architecture score and CI workflow configuration tied to this commit. Activity counts provide context only."
_DRAFT_GAPS = {
    "code_audit": ("Code Audit has no accepted score for this assessment.",
                   "Auditoría de código no tiene una puntuación aceptada para esta evaluación."),
    "dependency_health": ("Dependency Health has no accepted score for this assessment.",
                          "Dependencias y ecosistema de librerías no tiene una puntuación aceptada para esta evaluación."),
    "secrets_review": ("Secrets Review has no accepted score for this assessment.",
                       "Revisión de exposición de secretos no tiene una puntuación aceptada para esta evaluación."),
    "static_analysis": ("Static Analysis has no accepted score for this assessment.",
                        "Análisis estático no tiene una puntuación aceptada para esta evaluación."),
    "ci_cd": ("CI/CD has no accepted score for this assessment.",
              "CI/CD no tiene una puntuación aceptada para esta evaluación."),
}
_CAPACITY_FORMULA = ("Delivery Capacity is {score}/100 after rounding "
                     "(60% × Architecture {architecture} + 40% × CI configuration {ci}). "
                     "Delivery speed was not measured.")
IMPORT_LABEL = "Python import conformance"
IMPORT_SCOPE = ("NICO's first-party review covers only four declared rules for direct Python imports in nico/local_scan_service.py. "
                "Complexity measurements are context only.")
PROXY_LABEL = "Delivery capacity proxy"
PROXY_SCOPE = ("This proxy combines first-party import conformance and CI workflow configuration. "
               "Delivery speed was not measured.")
PROXY_WEIGHTS = "The proxy weights import conformance at 60% and CI workflow configuration at 40%."
_PROXY_FORMULA = ("The delivery capacity proxy is {score}/100 after rounding "
                  "(60% × conformance to four direct Python import rules as assessed by NICO {architecture} "
                  "+ 40% × CI workflow configuration {ci}). Delivery speed was not measured.")
DECLARED_COPY_ES = {
    IMPORT_LABEL: "Cumplimiento de reglas de importación de Python",
    IMPORT_SCOPE: ("La evaluación de primera parte de NICO solo abarca cuatro reglas declaradas de importación directa de Python en "
                   "nico/local_scan_service.py. Las mediciones de complejidad solo aportan contexto."),
    PROXY_LABEL: "Indicador indirecto de capacidad de entrega",
    PROXY_SCOPE: ("Este indicador combina el cumplimiento de las reglas de importación evaluado por NICO "
                  "y la configuración de los flujos de CI. No se midió la velocidad de entrega."),
    PROXY_WEIGHTS: ("El indicador asigna un 60% al cumplimiento de las reglas de importación "
                    "y un 40% a la configuración de los flujos de CI."),
    _PROXY_FORMULA: ("El indicador indirecto de capacidad de entrega es de {score}/100 tras el redondeo "
                     "(60% × cumplimiento de cuatro reglas de importación directa de Python según NICO "
                     "{architecture} + 40% × configuración de los flujos de CI {ci}). "
                     "No se midió la velocidad de entrega."),
}
LABELS_ES = {
    **DECLARED_COPY_ES,
    **dict(_DRAFT_GAPS.values()),
    _CAPACITY_FORMULA: ("La capacidad de entrega es de {score}/100 tras el redondeo "
                        "(60% × Arquitectura {architecture} + 40% × configuración de CI {ci}). "
                        "No se midió la velocidad de entrega."),
    **dict(REASONS.values()),
    _WEIGHTED: "La puntuación de cada control se multiplica por su factor de aseguramiento antes de calcular el promedio ponderado. Las deducciones identificadas son independientes de este cálculo.",
    _WEIGHTED_UNAVAILABLE: "Las ponderaciones y los factores de aseguramiento conservados no permitieron verificar las puntuaciones mostradas.",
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


def uses_weighted_assurance(assessment: Mapping) -> bool:
    """Identify the explicit Ordinary publication model, never infer it from equal scores."""
    if MARKER not in assessment:
        return False
    from nico.comprehensive_evidence_quality_v1 import VERSION as evidence_version

    evidence = assessment.get("canonical_evidence_score_contract")
    if isinstance(evidence, Mapping):
        return evidence.get("version") == evidence_version
    maturity = assessment.get("maturity_signal")
    return (isinstance(maturity, Mapping)
            and maturity.get("scoring_method") == "weighted_controls_with_independent_execution_and_assurance_v51")


def weighted_evidence_projection(assessment: Mapping) -> dict | None:
    """Read the final weighted model independently of the provider's deduction contract."""
    if not uses_weighted_assurance(assessment):
        return None
    from nico.comprehensive_final_artifact_truth_v54 import weighted_score_diagnostics
    from nico.ordinary_scoring_ledgers import validated_weighted_rows

    try:
        rows = validated_weighted_rows(assessment)
        technical = assessment["technical_score"]
        adjusted = assessment["canonical_evidence_adjusted_score"]
        # Check publication aliases before the cover and v54 round their inputs.
        # The native canonical_technical_score can still hold the provider
        # mean. v58 synchronizes the score contract only at publication.
        maturity = assessment.get("maturity_signal", {})
        if (type(maturity.get("score", technical)) is not int or maturity.get("score", technical) != technical
                or type(maturity.get("source_score", technical)) is not int
                or maturity.get("source_score", technical) != technical
                or type(maturity.get("presented_score", technical)) is not int
                or maturity.get("presented_score", technical) not in (technical, adjusted)):
            return {}
        sources = [assessment, maturity,
                   assessment.get("comprehensive_score_truth", {}),
                   assessment.get("score_reconciliation", {}),
                   assessment.get("canonical_evidence_score_contract", {})]
        contract = assessment.get("score_contract", {})
        if contract.get("canonical_score_reconciled") is True:
            sources.append(contract)
        for source in sources:
            if not isinstance(source, Mapping):
                return {}
            for field, expected in (("technical_score", technical),
                                    ("evidence_adjusted_score", adjusted),
                                    ("canonical_evidence_adjusted_score", adjusted)):
                if field in source and (type(source[field]) is not int or source[field] != expected):
                    return {}
        diagnostic = weighted_score_diagnostics({"assessment": {
            "technical_score": technical, "canonical_evidence_adjusted_score": adjusted,
            "scoring_weights": rows,
        }})
        diagnostic["weighted_controls"] = sorted(
            (row["section_id"], row["technical_score"], row["weight"], row["assurance_factor"],
             row["included"], row["assurance_status"]) for row in rows
        )
        return diagnostic
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        # A malformed numeric input cannot support a calculation explanation.
        return {}


def score_explanation(assessment: Mapping, localize: Callable[[str], str] = lambda s: s) -> list[str]:
    """Never repair scores, synthesize missing penalties, or infer weighting."""
    unavailable = [localize(UNAVAILABLE)]
    weighted = weighted_evidence_projection(assessment)
    if weighted is not None:
        # Publication also synchronizes legacy aliases. Numerical agreement
        # alone cannot make a deduction formula explain a weighted result.
        if not weighted.get("rows") or weighted.get("matches") is not True:
            return [localize(_WEIGHTED_UNAVAILABLE)]
        return [
            f'{localize("Technical score")}: {weighted["canonical_technical_score"]}/100',
            localize(_WEIGHTED),
            f'{localize("Evidence-adjusted score")}: {weighted["canonical_evidence_adjusted_score"]}/100',
        ]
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


def report_score_population(assessment: Mapping, identity: Mapping) -> tuple[int, int] | None:
    """Reject a damaged score ledger before printing any part of a new report."""
    from nico.canonical_section_status_v1 import scored_control_counts

    counts = scored_control_counts(assessment)
    if MARKER in assessment:
        if (counts is None or not isinstance(identity, Mapping)
                or any(assessment.get(key) != identity.get(key)
                       for key in ("run_id", "repository", "commit_sha"))):
            raise ValueError("ordinary score evidence does not match the report")
    elif counts is None and not valid_score_population(assessment):
        raise ValueError("ordinary score evidence is incomplete")
    return counts


def scorecard_sections(assessment: Mapping, identity: Mapping) -> list[Mapping]:
    """Validate before filtering rows or skipping an empty legacy scorecard."""
    report_score_population(assessment, identity)
    return [row for row in assessment.get("sections") or [] if isinstance(row, Mapping)]


def capacity_explanation(assessment: Mapping, localize: Callable[[str], str]) -> str | None:
    """Display only the calculation verified against the retained score population."""
    if MARKER not in assessment or not valid_score_population(assessment):
        return None
    proof = next(row["score_input_provenance"] for row in assessment["sections"]
                 if row["id"] == "velocity_complexity")
    if proof["accepted_score"] is None:
        return None
    from nico.ordinary_score_inputs import DECLARED_VERSIONS

    formula = _PROXY_FORMULA if proof.get("architecture_policy") in DECLARED_VERSIONS else _CAPACITY_FORMULA
    return localize(formula).format(score=proof["accepted_score"],
                                    architecture=proof["architecture_score"], ci=proof["ci_score"])


def terminal_score_explanation(assessment: Mapping, localize: Callable[[str], str]) -> list[str]:
    """Keep the evidence disclosures when replacing the original scorecard pages."""
    lines = [localize("Technical-to-adjusted score explanation"),
             *score_explanation(assessment, localize)]
    if MARKER in assessment:
        calculation = capacity_explanation(assessment, localize)
        if calculation:
            lines.append(calculation)
        notes = unscored_control_notes(assessment, localize)
        if notes:
            lines.extend([localize(UNSCORED_CONTROLS_TITLE), *notes])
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
    if MARKER in assessment:
        if not valid_score_population(assessment):
            return []
        notes = [localize(REASONS[code][0])
                 for section in selected.values()
                 for code in section["score_input_provenance"]["reasons"]]
        if (assessment.get("human_review_required") is True and assessment.get("client_ready") is False
                and assessment.get("client_delivery_allowed") is False):
            from nico.canonical_section_status_v1 import scored_control_counts

            counts = scored_control_counts(assessment)
            if counts is not None and counts[0] < counts[1]:
                # The validated ledger identifies exclusions, not their causes.
                excluded = assessment["score_contract"]["scored_population"]["excluded_section_ids"]
                notes.extend(localize(_DRAFT_GAPS[key][0]) for key in excluded if key in _DRAFT_GAPS)
        return notes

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
