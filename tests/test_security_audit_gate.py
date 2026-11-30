from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.security_audit_gate import _gitleaks, build_manifest


def _write(root: Path, name: str, value: object) -> None:
    (root / name).write_text(json.dumps(value), encoding="utf-8")


def _write_json_lines(root: Path, name: str, values: list[dict[str, object]]) -> None:
    (root / name).write_text(
        "".join(json.dumps(value) + "\n" for value in values),
        encoding="utf-8",
    )


def _clean_evidence(root: Path) -> None:
    _write(root, "pip-audit.json", {"dependencies": [{"name": "nico", "vulns": []}]})
    _write(
        root,
        "npm-audit.json",
        {
            "metadata": {
                "vulnerabilities": {
                    "info": 0,
                    "low": 0,
                    "moderate": 0,
                    "high": 0,
                    "critical": 0,
                    "total": 0,
                }
            }
        },
    )
    _write(root, "bandit.json", {"results": []})
    _write(
        root,
        "bandit-triage.json",
        {"blocking": 0, "needs_review": 0, "candidate_false_positive": 0},
    )
    _write(root, "semgrep.json", {"results": [], "errors": []})
    _write(root, "osv-scanner.json", {"results": []})
    _write(root, "gitleaks.json", [])
    _write(root, "gitleaks-summary.json", {"status": "completed", "finding_count": 0})
    _write_json_lines(root, "trufflehog.json", [])
    _write(root, "trufflehog-summary.json", {"status": "completed", "finding_count": 0})
    _write(root, "typescript-summary.json", {"status": "completed_clean", "finding_count": 0})
    _write(
        root,
        "eslint-summary.json",
        {
            "status": "unavailable_not_configured",
            "finding_count": 0,
            "error_count": 0,
            "warning_count": 0,
            "configured": False,
        },
    )
    _write(root, "credential-scan.json", {"findings": []})


def test_clean_complete_evidence_passes_and_preserves_delivery_guardrails(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    manifest = build_manifest(tmp_path, repository="BoneManTGRM/NICO", run_id="123")
    assert manifest["worker_execution_state"] == "completed"
    assert manifest["security_gate"]["status"] == "passed"
    assert manifest["security_gate"]["blockers"] == []
    assert manifest["human_review_required"] is True
    assert manifest["client_delivery_allowed"] is False


def test_missing_required_scanner_fails_closed(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    (tmp_path / "semgrep.json").unlink()
    manifest = build_manifest(tmp_path)
    assert manifest["worker_execution_state"] == "failed"
    assert any("required scanner semgrep" in item for item in manifest["security_gate"]["blockers"])


def test_semgrep_parse_warning_preserves_findings_and_partial_capture(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write(tmp_path, "semgrep.json", {
        "results": [{"check_id": "review-rule", "path": "nico/store.py"}],
        "errors": [{"level": "warn", "type": "PartialParsing", "message": "private diagnostic body"}],
    })
    manifest = build_manifest(tmp_path)
    record = manifest["tools"]["semgrep"]
    assert record["finding_count"] == 1
    assert record["diagnostic_count"] == 1
    assert record["capture_complete"] is False
    assert manifest["partial_capture_tools"] == ["semgrep"]
    assert manifest["security_gate"]["scope"] == "blocking_risk_policy"
    assert manifest["security_gate"]["status"] == "passed"
    assert any("partial capture" in item for item in manifest["security_gate"]["review_required"])
    assert "private diagnostic body" not in json.dumps(manifest)


def test_semgrep_empty_diagnostics_retains_complete_capture_control(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    manifest = build_manifest(tmp_path)
    assert manifest["tools"]["semgrep"]["capture_complete"] is True
    assert manifest["partial_capture_tools"] == []


def test_any_known_production_dependency_vulnerability_blocks(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write(
        tmp_path,
        "npm-audit.json",
        {
            "metadata": {
                "vulnerabilities": {
                    "info": 0,
                    "low": 1,
                    "moderate": 0,
                    "high": 0,
                    "critical": 0,
                    "total": 1,
                }
            }
        },
    )
    manifest = build_manifest(tmp_path)
    assert any("npm audit reported 1" in item for item in manifest["security_gate"]["blockers"])


def test_secret_and_high_bandit_findings_block(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write(tmp_path, "credential-scan.json", {"findings": [{"type": "private_key"}]})
    _write(
        tmp_path,
        "bandit-triage.json",
        {"blocking": 1, "needs_review": 0, "candidate_false_positive": 0},
    )
    manifest = build_manifest(tmp_path)
    blockers = manifest["security_gate"]["blockers"]
    assert any("high-confidence secrets" in item for item in blockers)
    assert any("Bandit reported 1" in item for item in blockers)


def test_semgrep_workflow_shell_injection_blocks_but_review_rule_is_retained(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write(
        tmp_path,
        "semgrep.json",
        {
            "results": [
                {
                    "check_id": "yaml.github-actions.security.run-shell-injection.run-shell-injection",
                    "path": ".github/workflows/release.yml",
                },
                {
                    "check_id": "python.lang.security.audit.formatted-sql-query.formatted-sql-query",
                    "path": "nico/store.py",
                },
            ],
            "errors": [],
        },
    )
    manifest = build_manifest(tmp_path)
    semgrep = manifest["tools"]["semgrep"]
    assert semgrep["blocking"] == 1
    assert semgrep["needs_review"] == 1
    assert any("Semgrep reported 1" in item for item in manifest["security_gate"]["blockers"])
    assert any("semgrep retained 1" in item for item in manifest["security_gate"]["review_required"])


def test_gitleaks_redacted_test_fixture_is_retained_without_blocking(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    finding = {
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "File": "tests/test_redaction.py",
        "StartLine": 12,
        "Fingerprint": "fixture-fingerprint",
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})
    manifest = build_manifest(tmp_path)
    gitleaks = manifest["tools"]["gitleaks"]
    assert gitleaks["blocking"] == 0
    assert gitleaks["approved_test_placeholders"] == 1
    assert manifest["security_gate"]["status"] == "passed"
    assert any("gitleaks retained 1" in item for item in manifest["security_gate"]["review_required"])


def test_gitleaks_non_placeholder_finding_blocks_even_in_tests(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write(
        tmp_path,
        "gitleaks.json",
        [
            {
                "RuleID": "generic-api-key",
                "Secret": "not-a-redacted-placeholder",
                "File": "tests/test_redaction.py",
                "StartLine": 12,
                "Fingerprint": "unsafe-fingerprint",
            }
        ],
    )
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})
    manifest = build_manifest(tmp_path)
    assert manifest["tools"]["gitleaks"]["blocking"] == 1
    assert any("gitleaks reported 1" in item for item in manifest["security_gate"]["blockers"])


def test_gitleaks_accepts_only_the_exact_public_sara_verifier_digest(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    finding = {
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "File": "nico/admin_security.py",
        "StartLine": 14,
        "Match": 'DEPLOYED_SARA_OPERATOR_PASSWORD_SHA256 = "REDACTED"',
        "Fingerprint": "public-verifier-fingerprint",
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})

    manifest = build_manifest(tmp_path)

    gitleaks = manifest["tools"]["gitleaks"]
    assert gitleaks["blocking"] == 0
    assert gitleaks["approved_public_verifiers"] == 1
    assert gitleaks["triage"][0]["disposition"] == "approved_public_verifier_digest"
    assert manifest["security_gate"]["status"] == "passed"


def test_gitleaks_rejects_public_verifier_lookalikes(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    finding = {
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "File": "nico/another_module.py",
        "StartLine": 1,
        "Match": 'DEPLOYED_SARA_OPERATOR_PASSWORD_SHA256 = "REDACTED"',
        "Fingerprint": "lookalike-fingerprint",
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})

    manifest = build_manifest(tmp_path)

    assert manifest["tools"]["gitleaks"]["blocking"] == 1
    assert manifest["security_gate"]["status"] == "blocked"


def _trufflehog_finding(*, path: str, verified: bool) -> dict[str, object]:
    return {
        "SourceMetadata": {"Data": {"Git": {"file": path}}},
        "DetectorName": "Postgres",
        "Verified": verified,
        "Raw": "not-retained-in-manifest",
    }


def test_trufflehog_unverified_test_fixture_is_retained_without_exposing_raw_secret(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write_json_lines(
        tmp_path,
        "trufflehog.json",
        [_trufflehog_finding(path="tests/test_database.py", verified=False)],
    )
    _write(tmp_path, "trufflehog-summary.json", {"status": "completed", "finding_count": 1})
    manifest = build_manifest(tmp_path)
    trufflehog = manifest["tools"]["trufflehog"]
    assert trufflehog["blocking"] == 0
    assert trufflehog["approved_test_placeholders"] == 1
    assert "Raw" not in json.dumps(trufflehog)
    assert manifest["security_gate"]["status"] == "passed"


def test_trufflehog_verified_or_non_fixture_finding_blocks(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    _write_json_lines(
        tmp_path,
        "trufflehog.json",
        [
            _trufflehog_finding(path="tests/test_database.py", verified=True),
            _trufflehog_finding(path="nico/settings.py", verified=False),
        ],
    )
    _write(tmp_path, "trufflehog-summary.json", {"status": "completed", "finding_count": 2})
    manifest = build_manifest(tmp_path)
    assert manifest["tools"]["trufflehog"]["blocking"] == 2
    assert any("trufflehog reported 2" in item for item in manifest["security_gate"]["blockers"])


@pytest.mark.parametrize("path,deployment_id", [
    ("NICO-Ship-Checkpoint.md", "97d2fb09-0716-4cd7-b1ae-51509755dc50"),
    ("NICO-Ship-Checkpoint.md", "132496a3-be53-42f2-aab2-3f812583528a"),
    ("NICO-Ship-Checkpoint.md", "5ef9587d-d432-4246-8ea3-e382c5275860"),
    ("NICO-Ship-Checkpoint.md", "b486f62e-607e-40be-ab5d-219d1cd01f89"),
    ("NICO-Ship-Checkpoint.md", "7e14894a-4d8a-4fc3-8885-08bf7b0c6bb6"),
    ("NICO-Ship-Checkpoint.md", "be548d2c-58f0-401b-ba8c-8f17fe3688ef"),
    ("NICO-Ship-Checkpoint.md", "65874b41-82dc-4b7e-b842-fbd656a00594"),
    ("NICO-Ship-Checkpoint.md", "6b0447a3-1da7-476d-a758-af0ec6c2123b"),
    ("NICO-Ship-Checkpoint.md", "d9d51992-d34a-4348-a83d-1f760faaa6a8"),
    ("docs/operator-report-approval.md", "82eb5f88-2e22-4fe1-a482-44700f464557"),
    ("docs/operator-report-approval.md", "4b198570-42a7-48e7-be91-4d93bd808923"),
    ("docs/human-report-repair-acceptance.md", "57588a18-cd2e-43bf-a46d-4324a60d237a"),
    ("NICO-Ship-Checkpoint.md", "e2897040-1f8c-4559-95fd-44b961ef6c26"),
    ("NICO-Ship-Checkpoint.md", "4b5ff41e-ec40-486c-8461-83475ffa90a9"),
    ("NICO-Ship-Checkpoint.md", "9c1d37e7-7233-41fa-b2a4-41d2cf89302b"),
    ("NICO-Ship-Checkpoint.md", "b60e6737-9ed8-4ad0-b85d-2e771a02710d"),
    ("NICO-Ship-Checkpoint.md", "9097aa8a-f30c-4585-8de6-f5bdf2ffa209"),
])
def test_documented_railway_deployment_id_is_retained_but_other_credentials_block(
    tmp_path: Path, path: str, deployment_id: str,
) -> None:
    _clean_evidence(tmp_path)
    known = {
        "SourceMetadata": {"Data": {"Git": {"file": path}}},
        "DetectorName": "RailwayApp",
        "Verified": False,
        "Raw": deployment_id,
    }
    _write_json_lines(tmp_path, "trufflehog.json", [known])
    manifest = build_manifest(tmp_path)
    evidence = manifest["tools"]["trufflehog"]
    assert manifest["security_gate"]["status"] == "passed"
    assert evidence["finding_count"] == 1
    assert evidence["approved_nonsecret_identifiers"] == 1
    expected = ("approved_nonsecret_project_identifier" if deployment_id == "4b5ff41e-ec40-486c-8461-83475ffa90a9"
                else "approved_nonsecret_service_identifier" if deployment_id == "d9d51992-d34a-4348-a83d-1f760faaa6a8"
                else "approved_nonsecret_thread_identifier" if deployment_id == "9c1d37e7-7233-41fa-b2a4-41d2cf89302b"
                else "approved_nonsecret_deployment_identifier")
    assert evidence["triage"][0]["disposition"] == expected
    assert known["Raw"] not in json.dumps(evidence)
    for changed in (
        {"Verified": True},
        {"Raw": "unknown-credential"},
        {"DetectorName": "Other"},
        {"SourceMetadata": {"Data": {"Git": {"file": "nico/settings.py"}}}},
        {"SourceMetadata": {"Data": {"Git": {"file": (
            "docs/operator-report-approval.md" if "human-report" in path
            else "docs/human-report-repair-acceptance.md"
        )}}}},
    ):
        _write_json_lines(tmp_path, "trufflehog.json", [{**known, **changed}])
        manifest = build_manifest(tmp_path)
        assert manifest["security_gate"]["status"] == "blocked"
        assert manifest["tools"]["trufflehog"]["blocking"] == 1


def test_gitleaks_accepts_only_exact_public_cppcheck_source_blob_evidence(tmp_path: Path) -> None:
    _clean_evidence(tmp_path)
    commit = "923d5b92254f73aa297bb1f00c9929236125853f"
    path = "docs/evidence/pr1641-placement-ast-20260924/verification.json"
    finding = {
        "File": path,
        "Commit": commit,
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "Match": 'upstream_tokenlist_git_blob": "REDACTED"',
        "Fingerprint": commit + ":" + path + ":generic-api-key:45",
        "StartLine": 45, "EndLine": 45, "StartColumn": 5, "EndColumn": 76,
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})

    manifest = build_manifest(tmp_path)
    evidence = manifest["tools"]["gitleaks"]
    assert manifest["security_gate"]["status"] == "passed"
    assert evidence["blocking"] == 0
    assert evidence["approved_public_source_hashes"] == 1
    assert evidence["triage"][0]["disposition"] == "approved_public_source_hash"

    for changed in (
        {"Commit": "0" * 40},
        {"File": "docs/evidence/other.json"},
        {"StartLine": 46, "EndLine": 46},
        {"Match": 'other_hash": "REDACTED"'},
        {"Secret": "not-redacted"},
    ):
        _write(tmp_path, "gitleaks.json", [{**finding, **changed}])
        blocked = build_manifest(tmp_path)
        assert blocked["security_gate"]["status"] == "blocked"
        assert blocked["tools"]["gitleaks"]["blocking"] == 1

@pytest.mark.parametrize(
    "commit",
    (
        "923d5b92254f73aa297bb1f00c9929236125853f",
        "0f14a8dba3c0fa6d11d982e007492a7f543ccfb7",
    ),
)
def test_gitleaks_accepts_exact_reviewed_cppcheck_blob_across_pr1641_merge(
    tmp_path: Path, commit: str,
) -> None:
    _clean_evidence(tmp_path)
    path = "docs/evidence/pr1641-placement-ast-20260924/verification.json"
    finding = {
        "File": path,
        "Commit": commit,
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "Match": 'upstream_tokenlist_git_blob": "REDACTED"',
        "Fingerprint": commit + ":" + path + ":generic-api-key:45",
        "StartLine": 45,
        "EndLine": 45,
        "StartColumn": 5,
        "EndColumn": 76,
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})

    manifest = build_manifest(tmp_path)

    assert manifest["security_gate"]["status"] == "passed"
    assert manifest["tools"]["gitleaks"]["blocking"] == 0
    assert manifest["tools"]["gitleaks"]["triage"][0]["disposition"] == "approved_public_source_hash"


@pytest.mark.parametrize(
    "commit",
    (
        "684e5af5074c6e1c0cf4b67fa263b0d79b8beabf",
        "0f14a8dba3c0fa6d11d982e007492a7f543ccfb7",
    ),
)
def test_gitleaks_accepts_exact_reviewed_llvm_public_fingerprint_across_pr1641_merge(
    tmp_path: Path, commit: str,
) -> None:
    _clean_evidence(tmp_path)
    path = "docker/assessment-llvm17.lock.json"
    finding = {
        "File": path,
        "Commit": commit,
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "Match": 'llvm_signing_key_fingerprint": "REDACTED"',
        "Fingerprint": commit + ":" + path + ":generic-api-key:5",
        "StartLine": 5,
        "EndLine": 5,
        "StartColumn": 5,
        "EndColumn": 77,
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})

    manifest = build_manifest(tmp_path)

    assert manifest["security_gate"]["status"] == "passed"
    assert manifest["tools"]["gitleaks"]["blocking"] == 0
    assert (
        manifest["tools"]["gitleaks"]["triage"][0]["disposition"]
        == "approved_public_signing_fingerprint"
    )


@pytest.mark.parametrize(
    "path,line,match",
    (
        (
            "docker/assessment-llvm17.lock.json",
            5,
            'llvm_signing_key_fingerprint": "REDACTED"',
        ),
        (
            "docs/evidence/pr1641-placement-ast-20260924/verification.json",
            45,
            'upstream_tokenlist_git_blob": "REDACTED"',
        ),
    ),
)
def test_gitleaks_pr1641_merge_disposition_still_rejects_unknown_commits(
    tmp_path: Path, path: str, line: int, match: str,
) -> None:
    _clean_evidence(tmp_path)
    finding = {
        "File": path,
        "Commit": "f" * 40,
        "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "Match": match,
        "Fingerprint": ("f" * 40) + ":" + path + f":generic-api-key:{line}",
        "StartLine": line,
        "EndLine": line,
        "StartColumn": 5,
        "EndColumn": 77 if line == 5 else 76,
    }
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})

    manifest = build_manifest(tmp_path)

    assert manifest["security_gate"]["status"] == "blocked"
    assert manifest["tools"]["gitleaks"]["blocking"] == 1



def _clang_header_sdk_signing_fingerprint_finding() -> dict[str, object]:
    commit = "3de83e0c61d53b3f0fbfe284c764701cbb08d506"
    path = "docker/assessment-clang-header-sdk.lock.json"
    return {
        "File": path, "Commit": commit, "RuleID": "generic-api-key",
        "Secret": "REDACTED",
        "Match": 'llvm_signing_key_fingerprint": "REDACTED"',
        "Fingerprint": commit + ":" + path + ":generic-api-key:5",
        "StartLine": 5, "EndLine": 5, "StartColumn": 5, "EndColumn": 77,
    }


def test_gitleaks_retains_exact_public_clang_sdk_signing_fingerprint(tmp_path: Path) -> None:
    # Actual redacted observation in audit run 37376720147, artifact 11372481459.
    # The immutable source contains LLVM's publicly documented signing fingerprint.
    _clean_evidence(tmp_path)
    _write(tmp_path, "gitleaks.json", [_clang_header_sdk_signing_fingerprint_finding()])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})
    manifest = build_manifest(tmp_path)
    assert manifest["security_gate"]["status"] == "passed"
    evidence = manifest["tools"]["gitleaks"]
    assert evidence["finding_count"] == 1
    assert evidence["blocking"] == 0
    assert evidence["approved_public_signing_fingerprints"] == 1
    assert evidence["triage"][0]["disposition"] == "approved_public_signing_fingerprint"
    assert manifest["human_review_required"] is True
    assert manifest["client_delivery_allowed"] is False


@pytest.mark.parametrize("changed", (
    {"Commit": "f" * 40},
    {"File": "docker/assessment-llvm17.lock.json"},
    {"RuleID": "private-key"},
    {"Secret": "unreviewed-value"},
    {"Match": 'other_fingerprint": "REDACTED"'},
    {"Fingerprint": "different-observation"},
    {"StartLine": 6}, {"EndLine": 6},
    {"StartColumn": 6}, {"EndColumn": 78},
    {"StartLine": "5"}, {"Verified": True},
    {"Commit": "0f14a8dba3c0fa6d11d982e007492a7f543ccfb7"},
))
def test_gitleaks_clang_sdk_fingerprint_disposition_rejects_lookalikes(
    tmp_path: Path, changed: dict[str, object],
) -> None:
    _clean_evidence(tmp_path)
    finding = {**_clang_header_sdk_signing_fingerprint_finding(), **changed}
    _write(tmp_path, "gitleaks.json", [finding])
    _write(tmp_path, "gitleaks-summary.json", {"status": "completed", "finding_count": 1})
    manifest = build_manifest(tmp_path)
    assert manifest["security_gate"]["status"] == "blocked"
    assert manifest["tools"]["gitleaks"]["finding_count"] == 1
    assert manifest["tools"]["gitleaks"]["blocking"] == 1


# Redacted Gitleaks 8.30.1 observations, independently reproduced from exact commits.
CPP_SOURCE_DIGEST_LOCATIONS = (
    ('6eff8889db11a3ab31c3b04f5af053edb542d6e8',
     'docs/evidence/cppcheck-composed-runtime-20261012/fixed-final-source-sha256.json'),
    ('fc9a0a75ac2cdd614304d7483eb8cbaf3b161b01',
     'docs/evidence/cppcheck-pr1712-ast-integration-20261012/composed-source-sha256.json'),
)
CPP_SOURCE_DIGEST_OBSERVATIONS = [
    {'Commit': commit, 'File': path, 'RuleID': 'generic-api-key',
     'Secret': 'REDACTED', 'Match': name + '\": \"REDACTED\"',
     'Fingerprint': f'{commit}:{path}:generic-api-key:{line}',
     'StartLine': line, 'EndLine': line, 'StartColumn': 9, 'EndColumn': end}
    for commit, path in CPP_SOURCE_DIGEST_LOCATIONS
    for name, line, end in (('token.cpp', 8, 86), ('tokenize.cpp', 9, 89), ('tokenlist.cpp', 10, 90))
]


def _cpp_source_digest_evidence(root, findings):
    raw = json.dumps(findings).encode()
    (root / 'gitleaks.json').write_bytes(raw)
    (root / 'gitleaks-summary.json').write_text(json.dumps(
        {'status': 'completed', 'finding_count': len(findings)}))
    result = _gitleaks(root)
    assert (root / 'gitleaks.json').read_bytes() == raw
    return result


def test_six_source_digests_are_retained_with_exact_dispositions(tmp_path):
    _clean_evidence(tmp_path)
    result = _cpp_source_digest_evidence(tmp_path, CPP_SOURCE_DIGEST_OBSERVATIONS)
    manifest = build_manifest(tmp_path)
    assert manifest['security_gate']['status'] == 'passed'
    assert manifest['human_review_required'] is True
    assert manifest['client_delivery_allowed'] is False
    assert manifest['tools']['gitleaks']['triage'] == result['triage']
    assert result['finding_count'] == 6
    assert result['blocking'] == 0
    assert result['approved_public_source_hashes'] == 6
    assert len(result['triage']) == 6
    assert {x['disposition'] for x in result['triage']} == {'approved_public_source_hash'}
    assert {x['fingerprint'] for x in result['triage']} == {x['Fingerprint'] for x in CPP_SOURCE_DIGEST_OBSERVATIONS}


@pytest.mark.parametrize('finding', CPP_SOURCE_DIGEST_OBSERVATIONS)
@pytest.mark.parametrize('field,value', (
    ('Commit', '0' * 40), ('Commit', None),
    ('File', 'docs/evidence/other/source-sha256.json'),
    ('RuleID', 'aws-access-token'),
    ('Secret', 'synthetic-unreviewed-credential'), ('Secret', 'a' * 64),
    ('Secret', None), ('Match', 'token.cpp\": \"synthetic-unreviewed-credential\"'),
    ('Match', 'other.cpp\": \"REDACTED\"'),
    ('Fingerprint', 'different-observation'),
    ('StartLine', 11), ('EndLine', 11), ('StartColumn', 8), ('EndColumn', 91),
    ('StartLine', '8'), ('StartColumn', 9.0), ('EndColumn', None),
    ('Verified', True), ('Verified', 'false'), ('Verified', 0),
))
def test_changed_or_unmatched_observations_still_block(tmp_path, finding, field, value):
    changed = {**finding, field: value}
    result = _cpp_source_digest_evidence(tmp_path, [changed])
    assert result['finding_count'] == result['blocking'] == 1
    assert result['triage'][0]['disposition'] == 'blocking'


@pytest.mark.parametrize('finding', CPP_SOURCE_DIGEST_OBSERVATIONS)
@pytest.mark.parametrize('field', tuple(CPP_SOURCE_DIGEST_OBSERVATIONS[0]))
def test_incomplete_observations_still_block(tmp_path, finding, field):
    changed = dict(finding)
    del changed[field]
    assert _cpp_source_digest_evidence(tmp_path, [changed])['blocking'] == 1


@pytest.mark.parametrize('finding', CPP_SOURCE_DIGEST_OBSERVATIONS)
def test_another_commit_even_with_consistent_fingerprint_blocks(tmp_path, finding):
    changed = dict(finding, Commit='3dcdb6203068510917b033117ec8226e91ac532d')
    changed['Fingerprint'] = f"{changed['Commit']}:{changed['File']}:generic-api-key:{changed['StartLine']}"
    assert _cpp_source_digest_evidence(tmp_path, [changed])['blocking'] == 1


def test_crossed_commit_path_pair_and_real_credential_remain_blocking(tmp_path):
    _clean_evidence(tmp_path)
    swapped = dict(CPP_SOURCE_DIGEST_OBSERVATIONS[0])
    swapped['File'] = CPP_SOURCE_DIGEST_LOCATIONS[1][1]
    swapped['Fingerprint'] = f"{swapped['Commit']}:{swapped['File']}:generic-api-key:8"
    credential = dict(CPP_SOURCE_DIGEST_OBSERVATIONS[0], RuleID='aws-access-token', Verified=True,
                      Secret='synthetic-unreviewed-credential')
    result = _cpp_source_digest_evidence(tmp_path, [*CPP_SOURCE_DIGEST_OBSERVATIONS, swapped, credential])
    assert build_manifest(tmp_path)['security_gate']['status'] == 'blocked'
    assert result['finding_count'] == 8
    assert result['blocking'] == 2
    assert result['approved_public_source_hashes'] == 6
    assert [x['disposition'] for x in result['triage'][-2:]] == ['blocking', 'blocking']


NATIVE_SOURCE_HASH_OBSERVATIONS = json.loads(
    (Path(__file__).parent / 'fixtures/security/native_source_hash_observations.json').read_text()
)


def test_eleven_native_source_hashes_retain_artifacts_and_gates(tmp_path):
    _clean_evidence(tmp_path)
    result = _cpp_source_digest_evidence(tmp_path, NATIVE_SOURCE_HASH_OBSERVATIONS)
    assert result['finding_count'] == result['approved_public_source_hashes'] == 11
    assert result['blocking'] == 0
    assert len(result['triage']) == 11
    manifest = build_manifest(tmp_path)
    assert manifest['security_gate']['status'] == 'passed'
    assert manifest['human_review_required'] is True
    assert manifest['client_delivery_allowed'] is False


@pytest.mark.parametrize('finding', NATIVE_SOURCE_HASH_OBSERVATIONS)
@pytest.mark.parametrize('field,value', (
    ('Commit', '0' * 40), ('File', 'docs/unreviewed.txt'),
    ('RuleID', 'unreviewed-rule'), ('Secret', 'unredacted-value'),
    ('Match', 'unreviewed REDACTED context'), ('Fingerprint', 'different'),
    ('StartLine', 999), ('EndLine', 999), ('StartColumn', 999), ('EndColumn', 999),
    ('StartLine', '21'), ('StartColumn', 11.0), ('EndColumn', True),
    ('Commit', None), ('Verified', True), ('Verified', False),
    ('Verified', None), ('Verified', 0), ('Verified', 'false'),
))
def test_native_source_hash_disposition_rejects_changed_fields(tmp_path, finding, field, value):
    result = _cpp_source_digest_evidence(tmp_path, [{**finding, field: value}])
    assert result['finding_count'] == result['blocking'] == 1


@pytest.mark.parametrize('finding', NATIVE_SOURCE_HASH_OBSERVATIONS)
@pytest.mark.parametrize('field', tuple(NATIVE_SOURCE_HASH_OBSERVATIONS[0]))
def test_native_source_hash_disposition_requires_every_field(tmp_path, finding, field):
    changed = dict(finding)
    del changed[field]
    assert _cpp_source_digest_evidence(tmp_path, [changed])['blocking'] == 1


def test_native_source_hash_mixed_and_unknown_observations_block(tmp_path):
    _clean_evidence(tmp_path)
    original = NATIVE_SOURCE_HASH_OBSERVATIONS[0]
    unknown = dict(original, Commit='0' * 40)
    unknown['Fingerprint'] = f"{unknown['Commit']}:{unknown['File']}:generic-api-key:{unknown['StartLine']}"
    malformed = dict(original, Secret=None)
    findings = [*NATIVE_SOURCE_HASH_OBSERVATIONS, unknown, malformed]
    result = _cpp_source_digest_evidence(tmp_path, findings)
    assert result['finding_count'] == 13
    assert result['approved_public_source_hashes'] == 11
    assert result['blocking'] == 2
    assert build_manifest(tmp_path)['security_gate']['status'] == 'blocked'


def test_bandit_no_output_fallback_blocks_instead_of_claiming_clean(tmp_path):
    _clean_evidence(tmp_path)
    _write(tmp_path, "bandit.json", {"results": [], "errors": ["bandit emitted no JSON"]})
    manifest = build_manifest(tmp_path)
    assert manifest["security_gate"]["status"] == "blocked"
    assert manifest["tools"]["bandit"]["status"] == "unavailable"
