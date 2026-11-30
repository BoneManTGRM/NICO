from copy import deepcopy

from fastapi import HTTPException
import pytest

from nico.comprehensive_api_routes import require_automated_delivery_authorization
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, apply_comprehensive_stage_result, create_comprehensive_run_record
from nico.review_workload_truth_v1 import canonical_review_work_counts, verified_zero_review_work
from tests.test_exception_first_reviewer_api_v1 import _record
from tests.test_self_serve_report_issuance import owned_source_stages


COUNTS = {"scanner_candidate_review_work_units": 0, "exact_source_review_work_units": 0,
          "operational_context_review_work_units": 0, "total_unresolved_human_review_work_units": 0}
INTENT = {"automated_authorization_confirmed": True, "exact_artifact_confirmed": True,
          "automated_disclosure_confirmed": True}


def clean_report():
    record = _record(empty=True)
    record["stage_results"].update(owned_source_stages(record["identity"]["commit_sha"]))
    final = record["stage_results"][FINAL_REPORT_STAGE_ID]
    return record, final, final["report_package"]["json"]


@pytest.mark.parametrize("field", COUNTS)
@pytest.mark.parametrize("bad", ["missing", None, False, "0", 0.0, -1, 1])
def test_explicit_final_stage_counts_are_required_even_for_empty_rows(field, bad):
    record, final, canonical = clean_report()
    final["automated_review_workload"] = canonical_review_work_counts(canonical)
    assert final["automated_review_workload"] == COUNTS
    require_automated_delivery_authorization(record, INTENT)
    if bad == "missing":
        del final["automated_review_workload"][field]
    else:
        final["automated_review_workload"][field] = bad
    with pytest.raises(HTTPException) as denied:
        require_automated_delivery_authorization(record, INTENT)
    assert denied.value.detail["code"] == "automated_delivery_unresolved_review_work"


def test_legacy_decision_does_not_add_or_repair_missing_counts():
    record, final, _ = clean_report()
    with pytest.raises(HTTPException):
        require_automated_delivery_authorization(record, INTENT)
    assert "automated_review_workload" not in final


def test_final_stage_ignores_supplied_clearance_and_preserves_human_review_of_incomplete_evidence():
    template, _, canonical = clean_report()
    record = create_comprehensive_run_record(authorized=True, **template["identity"])
    register = canonical["client_finding_remediation_register"]
    register["operational_findings"] = [{"status": "open", "record_sources": 12}]
    register["summary"].update(decision_finding_count=1, operational_or_context_finding_count=1)
    for stage in COMPREHENSIVE_STAGES:
        result = {"status": "complete"}
        if stage == FINAL_REPORT_STAGE_ID:
            result.update(report_package={"json": canonical}, automated_review_workload=COUNTS)
        record = apply_comprehensive_stage_result(record, stage_id=stage, result=result)
    assert record["status"] == "review_required"
    assert record["human_review_required"] is True
    assert "automated_review_workload" not in record["stage_results"][FINAL_REPORT_STAGE_ID]


@pytest.mark.parametrize(("section", "field"), [
    ("summary", "decision_finding_count"), ("summary", "exact_source_code_finding_count"),
    ("summary", "operational_or_context_finding_count"), ("register", "code_findings"),
    ("register", "operational_findings"), ("scanner", "findings"), ("scanner", "candidate_record_count"),
    ("triage", "human_review_work_units"),
])
def test_missing_underlying_populations_cannot_qualify(section, field):
    _, _, canonical = clean_report()
    register = canonical["client_finding_remediation_register"]
    scanner = canonical["assessment"]["canonical_scanner_finding_register"]
    del {"register": register, "summary": register["summary"], "scanner": scanner,
         "triage": scanner["technical_triage"]}[section][field]
    assert canonical_review_work_counts(canonical) is None
    assert not verified_zero_review_work(canonical, COUNTS)


@pytest.mark.parametrize(("section", "field", "bad"), [
    ("triage", "workload_metrics", {"human_review_work_units": False}),
    ("triage", "candidates_requiring_individual_human_attention", 1),
    ("scanner", "candidate_record_count", "0"),
    ("summary", "operational_or_context_finding_count", 1),
    ("canonical", "exact_source_review_work_units", 1),
    ("canonical", "total_unresolved_human_review_work_units", 7),
    ("canonical", "operational_findings", [{"status": "open"}]),
    ("canonical", "canonical_findings", [{"path": "owned.py", "status": "open"}]),
])
def test_conflicting_projections_do_not_qualify(section, field, bad):
    _, _, canonical = clean_report()
    scanner = canonical["assessment"]["canonical_scanner_finding_register"]
    {"canonical": canonical, "summary": canonical["client_finding_remediation_register"]["summary"],
     "scanner": scanner, "triage": scanner["technical_triage"]}[section][field] = bad
    assert canonical_review_work_counts(canonical) is None


def test_hidden_scanner_work_and_nonzero_or_conflicting_finding_dispositions_block():
    _, _, canonical = clean_report()
    scanner = canonical["assessment"]["canonical_scanner_finding_register"]
    scanner.update(findings=[{"review_routing_class": "HUMAN_TECHNICAL_REVIEW"}], candidate_record_count=1)
    assert not verified_zero_review_work(canonical, COUNTS)
    scanner.update(findings=[], candidate_record_count=0)
    finding = {"status": "open", "path": "owned.py", "finding_id": "owned"}
    register = canonical["client_finding_remediation_register"]
    register["summary"].update(exact_source_code_finding_count=1, decision_finding_count=1)
    register["code_findings"] = [finding]
    canonical["canonical_findings"] = [finding]
    assert canonical_review_work_counts(canonical)["exact_source_review_work_units"] == 1
    assert not verified_zero_review_work(canonical, COUNTS)
    finding.update(disposition="resolved")
    assert canonical_review_work_counts(canonical) is None
    finding.update(status="resolved")
    assert verified_zero_review_work(canonical, COUNTS)
    canonical["canonical_findings"] = [dict(finding, status="open", disposition="pending")]
    assert not verified_zero_review_work(canonical, COUNTS)
    canonical["canonical_findings"] = [finding]
    canonical["assessment"]["client_finding_remediation_register"] = deepcopy(register)
    canonical["assessment"]["client_finding_remediation_register"]["code_findings"][0]["status"] = "open"
    assert canonical_review_work_counts(canonical) is None
    finding["record_sources"] = 12
    assert canonical_review_work_counts(canonical) is None


def test_scanner_derived_human_finding_cannot_disappear_from_both_counts():
    _, _, canonical = clean_report()
    row = {"path": "owned.py", "record_source": "scanner_finding", "status": "open",
           "finding_id": "decision-A", "human_disposition_required": True}
    register = canonical["client_finding_remediation_register"]
    register["code_findings"] = [row]
    register["summary"].update(exact_source_code_finding_count=1, decision_finding_count=1)
    canonical["canonical_findings"] = [row]
    assert canonical_review_work_counts(canonical) is None
    scanner = canonical["assessment"]["canonical_scanner_finding_register"]
    scanner.update(candidate_record_count=1, findings=[{"candidate_id": "scanner-B",
                                                       "review_routing_class": "AUTOMATED_TRIAGE_COMPLETE"}])
    assert not verified_zero_review_work(canonical, COUNTS)
