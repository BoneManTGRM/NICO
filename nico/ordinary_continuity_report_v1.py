"""Private observations from an authorized restored run. No grant or review authority."""
from nico.comprehensive_final_report_execution_boundary_v4 import _validate_package
from nico.comprehensive_exact_artifact_hash_binding_v1 import _validate_exact_artifact_hashes
from nico.comprehensive_review_decision_v1 import review_artifact_identity
from nico.comprehensive_review_work_safe_v1 import review_work_projection
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, REQUESTER_SOURCE_POLICY
from nico.ordinary_score_inputs import MARKER, _digest, validate_stage_projection
from nico.ordinary_scoring_ledgers import LEDGER, publication_scoring_stage, valid_provider_ledger
from nico.report_score_explanation import report_score_population, weighted_evidence_projection

PREDICATES = ("scoring", "report", "approval_boundary")
_SCORING = "evidence_reconciliation_and_scoring"
_SCOPE = ("run_id", "repository", "commit_sha", "evidence_ledger_id", "report_language")


def _require(condition):
    if not condition:
        raise ValueError("continuity_mismatch")


def _stage(record, name):
    stage = record["stage_results"][name]
    _require(name in record["completed_stages"] and stage["stage_id"] == name
             and stage["status"] == "complete" and stage["human_review_required"] is True
             and stage["client_delivery_allowed"] is False
             and all(stage[k] == record["identity"][k] for k in _SCOPE))
    return stage


def _scoring(record, package):
    stages, identity = record["stage_results"], record["identity"]
    _report_binding(record, package)
    scoring = _stage(record, _SCORING)
    original, final = scoring["assessment"], package["json"]["assessment"]
    _require(original[MARKER] == final[MARKER] and original[LEDGER] == final[LEDGER])
    validate_stage_projection(original, stages)
    _require(valid_provider_ledger(original) and valid_provider_ledger(final))
    ledger = original[LEDGER]
    _require(ledger["control_sha256"] == {s["id"]: _digest(s) for s in original["sections"]}
             and ledger["scores"] == {s["id"]: s["presented_score"] for s in original["sections"]})
    counts = report_score_population(original, identity)
    published = report_score_population(final, identity)
    retained = scoring["evidence"]["scored_sections"]
    _require(counts is not None and published is not None and type(retained) is int
             and 0 < retained <= 7 and counts == published == (retained, 7))
    # Scanner reconciliation can legitimately change the static row and publication totals.
    replay = publication_scoring_stage(stages)["assessment"]
    expected, actual = map(weighted_evidence_projection, (replay, final))
    _require(isinstance(final["score_reconciliation"], dict)
             and expected and actual and expected["matches"] is True and actual["matches"] is True
             and expected["weighted_controls"] == actual["weighted_controls"]
             and all(replay[k] == final[k] for k in ("technical_score", "canonical_evidence_adjusted_score")))
    reason = "scores_with_abstentions" if counts[0] < counts[1] else "scores_reconciled"
    return reason, _digest([ledger, actual["weighted_controls"]])


def _report_binding(record, package):
    final = _stage(record, FINAL_REPORT_STAGE_ID)
    canonical = package["json"]
    report_id = package["report_id"]
    _require(("requester_source_policy" not in final or final["requester_source_policy"] == REQUESTER_SOURCE_POLICY)
             and type(report_id) is str and report_id.strip() and final["report_id"] == report_id
             and all(row.get("report_id", report_id) == report_id
                     for row in (final.get("evidence", {}), canonical, canonical["identity"]))
             and all(row.get(k, final["report_language"]) == final["report_language"]
                     for row in (package, canonical, canonical["assessment"]) for k in ("report_language", "locale"))
             and all(canonical["identity"][k] == record["identity"][k]
                     for k in (*_SCOPE, "customer_id", "project_id")))


def _report(record, package):
    _report_binding(record, package)
    _require(_validate_package(package, record["identity"])[0] is True
             and package["canonical_truth_sha256"] == package["canonical_json_sha256"])
    _validate_exact_artifact_hashes(package)
    return "draft_artifacts_bound", review_artifact_identity(record)["report_artifact_digest"]


def _approval(record, package):
    _require(record["status"] == "review_required" and record["terminal"] is True
             and record["human_review_completed"] is False and not record.get("review_history")
             and all(record.get(k) is None for k in ("review_decision", "accepted_edition",
                                                     "approved_delivery_package", "operator_delivery_edition")))
    canonical = package["json"]
    for row in (record, record["stage_results"][FINAL_REPORT_STAGE_ID], package, canonical, canonical["assessment"]):
        _require(row["human_review_required"] is True and row["client_delivery_allowed"] is False
                 and row.get("human_review_completed", False) is False)
    _require(canonical["human_review_completed"] is False and package["review_package_ready"] is True
             and package["report_finality"] == "automated_draft"
             and package["approval_status"] == "pending_human_approval"
             and package["delivery_status"] == "blocked_pending_human_approval")
    ready = review_work_projection(record)["ready_for_final_approval"]
    _require(type(ready) is bool)
    return ("draft_review_ready" if ready else "draft_review_pending"), _digest(review_artifact_identity(record))


def observe_report(record):
    """Report only bounded outcomes. Pending review is compatible with a valid draft."""
    results = {}
    for name, check in zip(PREDICATES, (_scoring, _report, _approval), strict=True):
        try:
            package = record["stage_results"][FINAL_REPORT_STAGE_ID]["report_package"]
            if name == "approval_boundary":
                if results["report"]["status"] == "missing":
                    results[name] = {"status": "missing", "reason": "approval_boundary_evidence_missing"}
                    continue
                _require(results["report"]["status"] == "verified")
            reason, digest = check(record, package)
            results[name] = {"status": "verified", "reason": reason, "sha256": digest}
        except KeyError:
            results[name] = {"status": "missing", "reason": name + "_evidence_missing"}
        except (ValueError, TypeError, IndexError, AttributeError, OverflowError, RecursionError):
            results[name] = {"status": "failed", "reason": name + "_mismatch"}
    # Detached identities are checked against retained bytes only by the report predicate.
    if results["scoring"]["status"] == "verified" and results["report"]["status"] != "verified":
        results["scoring"] = {"status": results["report"]["status"], "reason": "scoring_report_unverified"}
    return results
