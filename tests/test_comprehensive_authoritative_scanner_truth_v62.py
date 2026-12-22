from __future__ import annotations

from pathlib import Path
import hashlib
import pytest

from nico.comprehensive_authoritative_scanner_truth_v62 import (
    reconcile_authoritative_scanner_truth,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLS = [
    "pip-audit",
    "npm-audit",
    "osv-scanner",
    "bandit",
    "semgrep",
    "eslint",
    "typescript",
    "gitleaks",
    "trufflehog",
]


@pytest.mark.parametrize("supported_node_inputs", [False, True])
@pytest.mark.parametrize("completed", [False, True])
def test_section_populations_follow_final_applicability(supported_node_inputs, completed):
    """Configured dependency tools are not proof of their applicability."""
    from copy import deepcopy

    paths = ["src/main.py", "requirements.txt"]
    if supported_node_inputs:
        paths += ["package.json", "package-lock.json"]
    records = [_record(name, completed=completed) for name in TOOLS[:3]]
    canonical = {
        "repository_evidence": {"file_evidence": {"sampled_paths": paths}},
        "assessment": {"technical_score": 74, "sections": [{
            "id": "dependency_health",
            "evidence": ["Applicable analyzers: pip-audit, npm-audit, osv-scanner."],
            "unavailable": ([] if completed else [
                "Incomplete applicable analyzers: pip-audit, npm-audit, osv-scanner.",
                "Repository execution limit exceeded.",
            ]),
        }]},
        "requested_scanner_records": records,
        "scanner_execution_records": records,
        "live_scanner_evidence": {"tools_requested": TOOLS[:3]},
    }
    original = deepcopy(canonical)
    result = reconcile_authoritative_scanner_truth(canonical)
    section = result["assessment"]["sections"][0]
    # requirements.txt proves pip-audit and osv-scanner; no Node input proves npm-audit.
    applicable = "pip-audit, npm-audit, osv-scanner" if supported_node_inputs else "pip-audit, osv-scanner"
    assert section["evidence"][0] == f"Applicable analyzers: {applicable}."
    if not supported_node_inputs:
        assert "Applicability unproven analyzers: npm-audit." in section["evidence"]
    if not completed:
        assert f"Incomplete applicable analyzers: {applicable}." in section["unavailable"]
        assert "Repository execution limit exceeded." in section["unavailable"]
        if not supported_node_inputs:
            assert "Incomplete analyzers with unproven applicability: npm-audit." in section["unavailable"]
    else:
        assert section["unavailable"] == []
    assert result["assessment"]["technical_score"] == 74
    assert canonical == original
    assert reconcile_authoritative_scanner_truth(result)["assessment"]["sections"] == result["assessment"]["sections"]


def test_missing_records_preserve_unresolved_execution_limitations():
    result = reconcile_authoritative_scanner_truth({
        "assessment": {"sections": [{
            "id": "dependency_health",
            "evidence": ["Applicable analyzers: npm-audit."],
            "unavailable": ["Incomplete applicable analyzers: npm-audit."],
        }]},
    })
    section = result["assessment"]["sections"][0]
    assert section["evidence"] == ["Applicability unproven analyzers: npm-audit."]
    assert section["unavailable"] == ["Incomplete analyzers with unproven applicability: npm-audit."]


def test_population_projection_preserves_raw_scanner_and_supplied_evidence():
    from copy import deepcopy

    literal = "Applicable analyzers: npm-audit."
    payload = {"evidence": [literal], "unavailable": ["Incomplete applicable analyzers: npm-audit."]}
    record = {**_record("npm-audit", completed=False), "native_json_output": payload,
              "raw_artifact": {"text": literal, "sha256": hashlib.sha256(literal.encode()).hexdigest()}}
    source = {
        "requested_scanner_records": [record], "scanner_execution_records": [record],
        "assessment": {"sections": [{"id": "dependency_health", "evidence": [literal]}]},
        "stage_summaries": [
            {"stage_id": "dependency_security_static_analysis", "evidence": [literal, deepcopy(payload)]},
            {"stage_id": "client_human_evidence_requirements", "evidence": [literal]},
            {"stage_id": "client_evidence_summary", "evidence": [literal]},
        ],
    }
    original = deepcopy(source)
    result = reconcile_authoritative_scanner_truth(source)
    for owner in (result, result["assessment"]):
        for key in ("requested_scanner_records", "scanner_execution_records"):
            assert owner[key][0]["native_json_output"] == payload
            assert owner[key][0]["raw_artifact"] == record["raw_artifact"]
    assert result["stage_summaries"][0]["evidence"] == [
        "Applicability unproven analyzers: npm-audit.", payload,
    ]
    assert result["stage_summaries"][1:] == source["stage_summaries"][1:]
    assert source == original


def _record(name: str, *, completed: bool = True, source: str = "json") -> dict:
    return {
        "scanner_name": name,
        "status": "completed" if completed else "failed",
        "completed": completed,
        "verified": completed,
        "verified_for_this_report": completed,
        "exact_commit_match": True,
        "commit_sha": "a" * 40,
        "artifact_hash": hashlib.sha256(name.encode("utf-8")).hexdigest(),
        "finding_count": 0,
        "execution_source": source,
        "failure_reason": "" if completed else "scanner execution failed",
    }


@pytest.mark.parametrize("paths,expected_count,expected_status", [
    (["src/main.js"], 0, "supported_scope"),
    ([], 1, "unverified"),
])
def test_reconciliation_refreshes_existing_assurance_from_final_applicability(paths, expected_count, expected_status):
    from nico.comprehensive_score_assurance_ledger_v45 import bind_source_security_assurance
    from tests.test_snapshot_repository_evidence import report_coverage

    raw = _record("semgrep")
    raw.update(applicable=None, applicability_state="applicability_unproven", verified_complete=True)
    identity = dict(repository="example/applicability", run_id="run-1", commit_sha=raw["commit_sha"])
    # Keep acquisition and execution verified in both arms. A C header
    # alone supplies no positive Python/Node applicability signal for Semgrep.
    files = {path: "const x = 1;" for path in paths} or {"src/main.h": "int x;"}
    coverage = report_coverage(identity, files, list(files))
    observed = dict(scanner_name="semgrep", execution_status="completed_clean",
                    execution_evidence_verified=True, execution_observed=True,
                    output_capture_complete=True, returncode_valid=True, timed_out=False,
                    output_truncated=False, observed_finding_count=0)
    provenance = dict(assessment_run_id=identity["run_id"], assessed_repository_commit=identity["commit_sha"],
                      scanner_execution_evidence=dict(identity, verification_status="verified",
                                                      scanner_records=[observed]))
    canonical = bind_source_security_assurance({
        "identity": identity,
        "repository_evidence": {"file_evidence": {"sampled_paths": list(files)}},
        "assessment": {"technical_score": 74, "nico_release_provenance": provenance},
        "stage_summaries": [{"profile_coverage": coverage}],
        "requested_scanner_records": [raw],
        "scanner_execution_records": [raw],
        "live_scanner_evidence": {"tools_requested": ["semgrep"], "tools_run": ["semgrep"]},
    })
    assert canonical["source_security_assurance"]["unproven_applicability_count"] == 1
    result = reconcile_authoritative_scanner_truth(canonical)
    assurance = result["source_security_assurance"]
    assert assurance["unproven_applicability_count"] == expected_count
    assert assurance["status"] == expected_status
    assert assurance == result["assessment"]["source_security_assurance"]
    assert assurance["coverage_metrics"] == canonical["source_security_assurance"]["coverage_metrics"]
    assert result["assessment"]["technical_score"] == 74
    assert assurance["missing_evidence_is_pass"] is False
    assert assurance["missing_evidence_is_fail"] is False
    assert canonical["source_security_assurance"]["unproven_applicability_count"] == 1


def test_live_manifest_preserves_failed_bandit_even_if_finalizer_drops_record() -> None:
    records = [_record(name) for name in TOOLS if name != "bandit"]
    canonical = {
        "repository_evidence": {"file_evidence": {"sampled_paths": ["src/main.py", "requirements.txt", "src/main.ts", "package.json"]}},
        "assessment": {
            "technical_score": 92,
            "maturity_level": "Senior",
            "incomplete_analyzers": ["bandit", "gitleaks"],
            "analyzer_execution_coverage": 78,
            "sections": [
                {
                    "label": "Static Analysis",
                    "summary": "Analyzer execution coverage is 88%.",
                    "analyzer_execution_coverage": 88,
                }
            ],
        },
        "scanner_execution_records": records,
        "live_scanner_evidence": {
            "tools_requested": TOOLS,
            "tools_run": [name for name in TOOLS if name != "bandit"],
            "failed_tools": ["bandit"],
            "unavailable_tools": [],
            "timed_out_tools": [],
        },
        "provenance": {
            "completed_applicable_analyzers": 9,
            "incomplete_applicable_analyzers": 0,
            "analyzer_execution_coverage": 100,
        },
    }

    result = reconcile_authoritative_scanner_truth(canonical)
    contract = result["client_readiness_contract"]

    assert result["analyzer_execution_coverage"] == 89
    assert result["assessment"]["analyzer_execution_coverage"] == 89
    assert result["assessment"]["incomplete_analyzers"] == ["bandit"]
    assert result["provenance"]["analyzer_execution_coverage"] == 89
    assert result["provenance"]["incomplete_applicable_analyzers"] == 1
    assert "coverage is 89%" in result["assessment"]["sections"][0]["summary"]
    assert result["assessment"]["maturity_level"] == "Exceptional"
    assert contract["coverage_numerator"] == 8
    assert contract["coverage_denominator"] == 9
    assert contract["incomplete_analyzers"] == ["bandit"]
    assert contract["recursive_stale_projection_counts_ignored"] is True
    assert contract["authoritative_source"] == (
        "direct_exact_run_records_plus_live_scanner_manifest"
    )


def test_live_manifest_and_exact_records_produce_honest_full_coverage() -> None:
    canonical = {
        "repository_evidence": {"file_evidence": {"sampled_paths": ["src/main.py", "requirements.txt", "src/main.ts", "package.json"]}},
        "assessment": {
            "technical_score": 92,
            "maturity_level": "Senior",
            "incomplete_analyzers": ["bandit", "gitleaks"],
            "analyzer_execution_coverage": 78,
        },
        "scanner_execution_records": [
            _record(
                name,
                source="canonical_bandit_json_v62" if name == "bandit" else "json",
            )
            for name in TOOLS
        ],
        "live_scanner_evidence": {
            "tools_requested": TOOLS,
            "tools_run": TOOLS,
            "failed_tools": [],
            "unavailable_tools": [],
            "timed_out_tools": [],
        },
    }

    result = reconcile_authoritative_scanner_truth(canonical)
    contract = result["client_readiness_contract"]

    assert result["analyzer_execution_coverage"] == 100
    assert result["completed_applicable_analyzers"] == 9
    assert result["incomplete_applicable_analyzers"] == 0
    assert result["assessment"]["incomplete_analyzers"] == []
    assert contract["coverage_numerator"] == 9
    assert contract["coverage_denominator"] == 9
    assert contract["incomplete_analyzers"] == []
    assert contract["maturity_label"] == "Exceptional"


def test_python_sample_keeps_unknown_node_inputs_in_required_execution_denominator() -> None:
    records = [_record(name) for name in TOOLS[:]]
    reasons = {
        "npm-audit": "No package-lock.json with an adjacent package.json was found.",
        "eslint": "No supported JavaScript or TypeScript source files were found in apps/web/app.",
        "typescript": "Project dependencies were not prepared.",
    }
    for record in records:
        name = record["scanner_name"]
        if name in reasons:
            record.update(
                {
                    "status": "unavailable",
                    "state": "unavailable",
                    "completed": False,
                    "verified": False,
                    "verified_for_this_report": False,
                    "failure_reason": reasons[name],
                }
            )

    canonical = {
        "identity": {"commit_sha": "a" * 40},
        "repository_evidence": {
            "file_evidence": {
                "sampled_paths": ["requirements.txt", "app.py", "src/service.py"]
            },
            "dependency_evidence": {"manifest_paths": ["requirements.txt"]},
        },
        "assessment": {
            "technical_score": 76,
            "sections": [
                {
                    "id": "dependency_library_ecosystem",
                    "unavailable": [
                        "Incomplete applicable analyzers: npm-audit."
                    ],
                },
                {
                    "id": "static_analysis",
                    "unavailable": [
                        "Incomplete applicable analyzers: eslint, typescript."
                    ],
                },
            ],
        },
        "requested_scanner_records": records,
        "scanner_execution_records": [
            record for record in records if record["scanner_name"] not in reasons
        ],
        "live_scanner_evidence": {
            "tools_requested": TOOLS,
            "tools_run": [name for name in TOOLS if name not in reasons],
            "failed_tools": [],
            "unavailable_tools": list(reasons),
            "timed_out_tools": [],
        },
    }

    result = reconcile_authoritative_scanner_truth(canonical)
    contract = result["client_readiness_contract"]

    assert result["analyzer_execution_coverage"] == 67
    assert result["completed_applicable_analyzers"] == 6
    assert result["incomplete_applicable_analyzers"] == 0
    assert len(result["requested_scanner_records"]) == 9
    assert len(result["scanner_execution_records"]) == 9
    assert result["not_applicable_scanner_records"] == []
    assert contract["coverage_numerator"] == 6
    assert contract["coverage_denominator"] == 9
    assert set(contract["incomplete_analyzers"]) == set(reasons)
    assert set(contract["applicability_unproven_scanners"]) == set(reasons)
    assert contract["not_applicable_exact_run_scanners"] == []
    assert result["delivery_gate"]["analyzer_evidence_ready"] is False
    assert all(section.get("unavailable") for section in result["assessment"]["sections"])


def test_node_only_run_requires_observed_inventory_before_removing_applicable_blockers(tmp_path) -> None:
    records = [_record(name) for name in TOOLS]
    bandit_record = next(item for item in records if item["scanner_name"] == "bandit")
    bandit_record["status"] = "completed_with_findings"
    bandit_record["state"] = "completed_with_findings"
    bandit_record["exit_code"] = 1
    pip_record = next(item for item in records if item["scanner_name"] == "pip-audit")
    pip_record.update(
        {
            "state": "unavailable",
            "status": "unavailable",
            "completed": False,
            "verified": False,
            "verified_complete": False,
            "verified_for_this_report": False,
            "failure_reason": "requirements.txt was not found.",
        }
    )
    canonical = {
        "identity": {"commit_sha": "a" * 40},
        "repository_evidence": {
            "file_evidence": {"sampled_paths": ["package.json", "src/index.ts"]},
            "dependency_evidence": {"manifest_paths": ["package.json"]},
        },
        "summary": (
            "Evidence-Adjusted readiness is 85/100 versus technical maturity 89/100."
        ),
        "assessment": {
            "technical_score": 89,
            "evidence_adjusted_score": 85,
            "canonical_evidence_adjusted_score": 85,
            "score_formula": "89 - 0 - 4 = 85",
            "maturity_signal": {
                "technical_score": 89,
                "evidence_adjusted_score": 85,
                "evidence_readiness_score": 85,
            },
            "score_contract": {
                "technical_score": 89,
                "missing_raw_payload_penalty": 0,
                "incomplete_analyzer_penalty": 4,
                "evidence_completeness_penalty": 4,
                "assurance_penalty": 4,
                "evidence_adjusted_score": 85,
                "score_formula": "89 - 0 - 0 - 4 - 0 = 85",
            },
            "evidence_coverage": {
                "percent": 89,
                "applicable_analyzers": 9,
                "completed_verified_analyzers": 8,
                "incomplete_analyzers": ["pip-audit"],
                "missing_raw_payload_penalty": 0,
                "incomplete_analyzer_penalty": 4,
                "evidence_completeness_penalty": 4,
            },
            "scanner_execution_summary": {
                "record_count": 9,
                "completed_count": 8,
                "verified_count": 8,
                "incomplete_count": 1,
            },
            "sections": [
                {
                    "id": "dependency_library_ecosystem",
                    "evidence": [
                        "Applicable analyzers: pip-audit, npm-audit, osv-scanner."
                    ],
                }
            ],
        },
        "v2_scanner_reconciliation": {
            "version": "nico.v2.scanner-reconciliation.v3",
            "record_count": 9,
            "completed_count": 8,
            "incomplete_count": 1,
        },
        "requested_scanner_records": records,
        "scanner_execution_records": records,
        "live_scanner_evidence": {
            "tools_requested": TOOLS,
            "tools_run": [name for name in TOOLS if name != "pip-audit"],
            "failed_tools": [],
            "unavailable_tools": ["pip-audit"],
            "timed_out_tools": [],
        },
    }

    unverified = reconcile_authoritative_scanner_truth(canonical)
    unverified_pip = next(item for item in unverified['evidence_health_summary']['phase14_analyzer_evidence']['analyzers'] if item['scanner'] == 'pip-audit')
    assert unverified_pip['status'] != 'not_applicable'
    from nico.node_scanner_applicability_v1 import inspect_node_inputs, observation_bytes, SOURCE_REASONS
    (tmp_path / 'package.json').write_text('{}')
    inventory = inspect_node_inputs(tmp_path, 'a' * 40)
    pip_record.update(commit_sha='a' * 40, applicability_evidence=inventory,
                      applicability_reason=SOURCE_REASONS['pip-audit'],
                      raw_artifact_retention_complete=True,
                      raw_artifact_sha256=hashlib.sha256(observation_bytes(inventory, 'pip-audit')).hexdigest())
    result = reconcile_authoritative_scanner_truth(canonical)
    phase14 = result["evidence_health_summary"]["phase14_analyzer_evidence"]
    pip_summary = next(
        item for item in phase14["analyzers"] if item["scanner"] == "pip-audit"
    )

    assert pip_summary["status"] == "not_applicable"
    assert pip_summary["required"] is False
    assert phase14["rejected_records"] == []
    assert not any(item["scanner"] == "pip-audit" for item in phase14["blockers"])
    assert not any(item["scanner"] == "evidence-contract" for item in phase14["blockers"])
    assert set(phase14["required_scanners"]) == set(TOOLS) - {"pip-audit"}
    assert result["evidence_health_summary"]["incomplete_analyzers"] == []
    assert result["evidence_health_summary"]["incomplete_scanner_records"] == []
    assert set(result["evidence_health_summary"]["completed_scanners"]) == set(TOOLS) - {
        "pip-audit"
    }
    assessment = result["assessment"]
    assert assessment["scanner_execution_summary"]["record_count"] == 9
    assert assessment["scanner_execution_summary"]["applicable_record_count"] == 7
    assert assessment["scanner_execution_summary"]["applicability_unproven_count"] == 1
    assert assessment["scanner_execution_summary"]["not_applicable_count"] == 1
    assert assessment["scanner_execution_summary"]["completed_count"] == 8
    assert assessment["scanner_execution_summary"]["incomplete_count"] == 0
    assert assessment["evidence_coverage"]["percent"] == 100
    assert assessment["evidence_coverage"]["applicable_analyzers"] == 7
    assert result["delivery_gate"]["analyzer_evidence_ready"] is False
    assert assessment["evidence_coverage"]["completed_verified_analyzers"] == 8
    assert assessment["evidence_coverage"]["incomplete_analyzer_penalty"] == 0
    assert assessment["evidence_adjusted_score"] == 89
    assert assessment["canonical_evidence_adjusted_score"] == 89
    assert assessment["maturity_signal"]["evidence_readiness_score"] == 89
    assert assessment["score_formula"] == "89 - 0 - 0 = 89"
    assert assessment["sections"][0]["evidence"] == [
        "Applicable analyzers: npm-audit, osv-scanner."
    ]
    assert "85/100" not in result["summary"]
    assert "89/100" in result["summary"]
    assert result["v2_scanner_reconciliation"]["completed_count"] == 8
    assert result["v2_scanner_reconciliation"]["incomplete_count"] == 0
    assert result["v2_scanner_reconciliation"]["not_applicable_count"] == 1


def test_report_runtime_reconciles_after_authoritative_projection_without_redesign() -> None:
    source = (
        ROOT / "nico" / "comprehensive_client_report_render_v60.py"
    ).read_text(encoding="utf-8")
    mobile = (
        ROOT / "nico" / "comprehensive_mobile_score_projection_v2.py"
    ).read_text(encoding="utf-8")

    assert "single_pass.project_authoritative_canonical = project" in source
    assert "reconcile_authoritative_scanner_truth(current(value))" in source
    assert '"single_pass_projection_bound": projection_bound' in source
    assert '"existing_renderer_preserved": True' in source
    assert '"redesign_performed": False' in source
    assert '"existing_report_renderer_preserved": True' in mobile
    assert '"report_redesign_performed": False' in mobile

@pytest.mark.parametrize("binding", [{}, {"target_sha": "a" * 40}, {"commit_sha": "b" * 40}])
def test_authoritative_completion_requires_matching_observed_revision(binding):
    from nico.comprehensive_authoritative_scanner_truth_v62 import _authoritative_truth, _phase14_records

    target = "a" * 40
    raw = _record("bandit")
    raw.pop("commit_sha")
    raw.update(binding)
    truth, _ = _authoritative_truth({"commit_sha": target, "requested_scanner_records": [raw]})
    assert truth["bandit"]["status"] == "incomplete"
    assert truth["bandit"]["completed"] is False
    [projected] = _phase14_records([raw], commit_sha=target)
    assert not (projected["status"] == "completed" and projected["commit_sha"] == target)
