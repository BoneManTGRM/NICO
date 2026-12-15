"""Seven-control eligibility for new Ordinary releases, independent of review clearance."""
from collections.abc import Mapping

from nico.ordinary_score_inputs import DECLARED_V2, DELIVERY, MARKER, _digest, marked, validate_stage_projection


def require_current_delivery_approval(record: Mapping, *, report=None) -> None:
    """Rejoin both protected inputs before the final live approval check."""
    stages = record["stage_results"]
    _require_current_inputs(record, stages["evidence_reconciliation_and_scoring"]["assessment"])
    _require_live_approval(record, report=report)


def _require_current_inputs(record: Mapping, original: Mapping) -> None:
    from nico.canonical_section_status_v1 import scored_control_counts
    from nico.ordinary_architecture_receipt import VERSION as receipt_version
    from nico.ordinary_workflow_receipt import VERSION as workflow_version

    stages = record["stage_results"]
    validate_stage_projection(original, stages)
    if MARKER not in original or scored_control_counts(original) != (7, 7):
        raise ValueError("ordinary_delivery_requires_seven_scored_controls")
    repo = stages["repository_and_delivery_evidence"]["repository_evidence"]
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    identity = record["identity"]
    scope = ("run_id", "repository", "commit_sha", "customer_id", "project_id")
    if (any(snapshot.get(k) != identity[k] for k in scope)
            or stages["evidence_reconciliation_and_scoring"]["evidence_ledger_id"] != identity["evidence_ledger_id"]):
        raise ValueError("ordinary_delivery_score_identity_mismatch")
    delivery = next(row["score_input_provenance"] for row in original["sections"]
                    if row["id"] == "velocity_complexity")
    # Stage replay validates the calculation, both receipt digests, the
    # application and its ledger. Historical versions cannot issue a new pair.
    if (delivery["accepted_score"] is None or delivery["version"] != DELIVERY
            or repo["architecture_receipt"]["version"] != receipt_version
            or repo["workflow_receipt"]["version"] != workflow_version):
        raise ValueError("ordinary_delivery_current_approval_required")


def _require_live_approval(record: Mapping, *, report=None) -> None:
    from nico.ordinary_architecture_approval import matching_approval

    from nico import declared_python_policy_v1 as declared

    stages = record["stage_results"]
    assessment = stages["evidence_reconciliation_and_scoring"]["assessment"]
    proof = next(s["score_input_provenance"] for s in assessment["sections"] if s["id"] == "architecture_debt")
    if proof["version"] in declared.VERSIONS:
        if proof["version"] == DECLARED_V2:
            from nico import declared_python_policy_v2 as policy
            from nico.controlled_start_receipt_v2 import require_delivery_start

            # A valid adoption alone cannot establish that this run was commissioned.
            # Keep report_record's locked, exact-edition authorization last.
            selected = policy._ADOPTED
            measurement = proof["declared_measurement"]
            if (type(selected) is not policy.Adoption or not measurement
                    or selected.run.run_id != record["identity"]["run_id"]
                    or selected.run.evidence_ledger_id != record["identity"]["evidence_ledger_id"]):
                raise ValueError("ordinary_delivery_current_approval_required")
            store = selected.report_store if report is None else report.store
            if require_delivery_start(policy._hold(selected), store) != measurement["decision_sha256"]:
                raise ValueError("ordinary_delivery_current_approval_required")
        result = declared.report_record({**record["identity"], "prior_stage_results": stages}, report=report)
        if result is None or result["score"] is None:
            raise ValueError("ordinary_delivery_current_approval_required")
        return
    repo = stages["repository_and_delivery_evidence"]["repository_evidence"]
    if matching_approval(repo["architecture_receipt"], record["identity"]["evidence_ledger_id"],
                         repo["architecture_approval"], scoring=True, report=report) is None:
        raise ValueError("ordinary_delivery_current_approval_required")


def delivery_scores(record: Mapping, canonical: Mapping, *, required: bool = False) -> Mapping | None:
    """Resolve the obligation from protected inputs even if a final marker disappeared."""
    from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID
    from nico.comprehensive_same_run_locale_report_v1 import _ordinary_score_projection
    from nico.ordinary_scoring_ledgers import LEDGER, publication_scoring_stage, valid_provider_ledger

    stages = record.get("stage_results") or {}
    original = stages.get("evidence_reconciliation_and_scoring", {}).get("assessment") or {}
    repo = stages.get("repository_and_delivery_evidence", {}).get("repository_evidence") or {}
    assessment = canonical.get("assessment") or {}
    if not (required or marked(repo) or "requester_source_policy" in (stages.get(FINAL_REPORT_STAGE_ID) or {})
            or any(key in row for row in (original, assessment) for key in (MARKER, LEDGER))):
        return None
    if MARKER not in original or original[MARKER] != assessment.get(MARKER):
        raise ValueError("ordinary_delivery_score_inputs_missing")
    _require_current_inputs(record, original)
    identity = canonical["identity"]
    if any(identity.get(key) != record["identity"][key]
           for key in ("run_id", "repository", "commit_sha", "customer_id", "project_id", "evidence_ledger_id")):
        raise ValueError("ordinary_delivery_score_identity_mismatch")
    projection = _ordinary_score_projection(assessment, identity, assessment.get("maturity_signal") or {})
    if projection["population"] != (7, 7):
        raise ValueError("ordinary_delivery_requires_seven_scored_controls")
    if (not valid_provider_ledger(original) or not valid_provider_ledger(assessment)
            or original[LEDGER] != assessment[LEDGER]
            or original[LEDGER]["control_sha256"] != {row["id"]: _digest(row) for row in original["sections"]}
            or original[LEDGER]["scores"] != {row["id"]: row["presented_score"] for row in original["sections"]}
            or not isinstance(assessment.get("score_reconciliation"), Mapping)):
        raise ValueError("ordinary_delivery_provider_ledger_mismatch")
    expected = {row["id"]: row["presented_score"] for row in original["sections"]}
    # The PDF verifier reads the canonical labels. Bind those to the provider's
    # sealed rows before either renderer translates them for presentation.
    labels = {row["id"]: row["label"] for row in original["sections"]}
    if (any(type(label) is not str or not label.strip() for label in labels.values())
            or len(set(labels.values())) != 7
            or labels != {row["id"]: row["label"] for row in assessment["sections"]}):
        raise ValueError("ordinary_delivery_control_labels_changed")
    # Publication reconciles scanner completion twice (v52 then v53).
    # Reuse that exact pure projection on protected pre-report stages. Even
    # an unchanged cell must not hide a required scanner correction.
    from nico.report_score_explanation import weighted_evidence_projection
    replay = publication_scoring_stage(stages)["assessment"]
    expected["static_analysis"] = next(row["presented_score"] for row in replay["sections"]
                                       if row["id"] == "static_analysis")
    if expected != dict(projection["controls"]):
        raise ValueError("ordinary_delivery_control_scores_changed")
    weighted = weighted_evidence_projection(replay)
    if (not weighted or weighted.get("matches") is not True
            or weighted["weighted_controls"] != projection["weighted_controls"]
            or (weighted["canonical_technical_score"], weighted["canonical_evidence_adjusted_score"])
            != projection["weighted_scores"]):
        raise ValueError("ordinary_delivery_control_evidence_changed")
    published = projection["publication_scores"]
    if (projection["weighted_scores"] != published
            or projection["cover_scores"] != tuple(f"{score}/100" for score in published)):
        raise ValueError("ordinary_delivery_score_totals_mismatch")
    _require_live_approval(record)
    return assessment


def verify_issued_scores(reader, cover: list[str], locale: str, assessment: Mapping) -> None:
    """Check the actual authorized PDF. Summary prose cannot substitute for a score cell."""
    from nico.report_score_explanation import LABELS_ES, terminal_score_explanation
    from nico.v2_dark_branded_cover import _score_pair
    from nico.v2_report_quality_repairs import _owned_scorecard_page_count

    if locale not in ("en", "es-MX"):
        raise ValueError("ordinary_delivery_locale_invalid")
    spanish = locale == "es-MX"
    labels = ("MADUREZ TÉCNICA", "AJUSTE POR EVIDENCIA") if spanish else (
        "TECHNICAL MATURITY", "EVIDENCE-ADJUSTED")
    for label, score in zip(labels, _score_pair(assessment), strict=True):
        if cover.count(label) != 1 or cover[cover.index(label) + 1] != score:
            raise ValueError("ordinary_delivery_cover_score_mismatch")
    prefix = "Controles técnicos puntuados:" if spanish else "Scored technical controls:"
    if [line for line in cover if line.startswith(prefix)] != [prefix + (" 7 de 7" if spanish else " 7 of 7")]:
        raise ValueError("ordinary_delivery_cover_population_mismatch")

    owned = [i for i, page in enumerate(reader.pages)
             if "/NICOScorecardPage" in page or "/NICOScorecardPages" in page]
    if not owned or owned[0] < 2 or _owned_scorecard_page_count(reader, owned[0]) != len(owned):
        raise ValueError("ordinary_delivery_scorecard_missing")
    # Both terminal tables repeat their headers on continuation pages. Locate
    # the column by its own printed heading, independent of column widths.
    heading = "PUNTUACIÓN" if spanish else "SCORE"
    rows = []
    controls = []
    pages = []
    for index in owned:
        cells = []

        def collect(text, cm, tm, font, size):
            if text.strip():
                cells.append((round(cm[4] + tm[4], 2), text.strip()))

        pages.append(reader.pages[index].extract_text(visitor_text=collect))
        for pos, (x, value) in enumerate(cells):
            if value.upper() == heading:
                if pos < 2 or cells[pos - 2][1] != "Control":
                    raise ValueError("ordinary_delivery_scorecard_header_missing")
                control_x = cells[pos - 2][0]
                # ReportLab emits each row in column order. Keep a wrapped
                # label with its own score, including across page splits.
                for left, text in cells[pos + 1:]:
                    if left == control_x:
                        controls.append(text)
                    elif left == x:
                        rows.append(("".join(controls), text))
                        controls.clear()
                break
    sections = assessment["sections"]
    if controls or [score for _, score in rows] != [f'{row["presented_score"]}/100' for row in sections]:
        raise ValueError("ordinary_delivery_scorecard_mismatch")

    def compact(value):
        return "".join(value.split())

    if spanish:
        from nico.comprehensive_spanish_canonical_report_v87 import _localize_tree
        sections = _localize_tree(sections, "sections", ("assessment", "sections"))
    expected = [compact(row.get("label") or row["id"]) for row in sections]
    if len(set(expected)) != 7 or [compact(label) for label, _ in rows] != expected:
        raise ValueError("ordinary_delivery_scorecard_controls_mismatch")
    explanation = terminal_score_explanation(assessment, lambda text: LABELS_ES.get(text, text) if spanish else text)
    if compact("".join(explanation)) not in compact("".join(pages)):
        raise ValueError("ordinary_delivery_score_explanation_mismatch")
