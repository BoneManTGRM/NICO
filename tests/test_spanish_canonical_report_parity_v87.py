from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping


def _quiet_report_worker(args, **kwargs) -> int | None:
    """Do not send child output or arguments to public pytest/JUnit failures."""
    try:
        return subprocess.run(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def _isolated_direct_translation_check(check):
    """Direct-helper contract must not inherit installed global literal guards.

    Execute the unchanged assertions in an owned interpreter, without removing
    or rebinding any translator in the test runner or production modules.
    """
    from functools import wraps

    @wraps(check)
    def isolated():
        import os
        import tempfile
        from tests.owned_worker_environment import owned_worker_environment
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="nico-direct-locale-") as temp:
            code = ("from tests.test_spanish_canonical_report_parity_v87 import "
                    + check.__name__ + "; " + check.__name__ + ".__wrapped__()")
            returncode = _quiet_report_worker([sys.executable, "-c", code], cwd=root,
                env=owned_worker_environment(root, Path(temp), os.environ), timeout=120)
        assert returncode == 0, "isolated Spanish translation check failed"
    return isolated

_REVIEW_SECTION_IDS = (
    "functional_qa",
    "platform_parity",
    "historical_trends_and_change_failure",
    "requirements_traceability",
    "stakeholder_and_business_alignment",
    "risk_reduction_and_executive_briefing",
    "six_month_roadmap",
    "staffing_sequencing_and_cost",
)


def _shape(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape(item) for item in value]
    return type(value).__name__


def test_spanish_review_copy_is_derived_from_the_english_section_contract() -> None:
    from nico.comprehensive_client_review_companion_v5 import _base_section_details

    for section_id in _REVIEW_SECTION_IDS:
        english = _base_section_details(section_id, spanish=False)
        spanish = _base_section_details(section_id, spanish=True)
        assert _shape(spanish) == _shape(english)
        for field in ("can_conclude", "cannot_conclude", "required_input"):
            assert len(spanish[field]) == len(english[field])

    assert (
        "Ningún fallo terminal de ejecución de analizadores se trata como aceptación funcional."
        in _base_section_details("functional_qa", spanish=True)["can_conclude"]
    )
    assert (
        "La madurez de la configuración inmutable de CI permanece separada de los resultados históricos."
        in _base_section_details(
            "historical_trends_and_change_failure",
            spanish=True,
        )["can_conclude"]
    )


def test_spanish_decision_summary_is_localized_before_pdf_layout() -> None:
    from nico import comprehensive_report_package as report_package
    from nico.comprehensive_decision_summary_truth_v1 import (
        install_comprehensive_decision_summary_truth_v1,
    )

    install_comprehensive_decision_summary_truth_v1()
    summary = report_package._decision_summary(
        {
            "repository": "BoneManTGRM/NICO",
            "commit_sha": "a" * 40,
            "report_language": "es-MX",
        },
        {
            "report_language": "es-MX",
            "limited_review_section_count": 7,
            "maturity_signal": {"level": "Sólido", "score": 89},
        },
        [],
    )

    assert summary.startswith(
        "NICO generó un borrador automatizado de Evaluación Técnica Integral"
    )
    assert "7 secciones de revisión del cliente" in summary
    assert "autorización de entrega al cliente" in summary
    assert "NICO generated an automated" not in summary

    limited_summary = report_package._decision_summary(
        {
            "repository": "BoneManTGRM/NICO",
            "commit_sha": "a" * 40,
            "report_language": "es-MX",
        },
        {
            "report_language": "es-MX",
            "maturity_signal": {"level": "Sólido", "score": 89},
        },
        [{"title": "QA funcional", "status": "failed"}],
    )
    assert (
        "1 etapa automatizada tiene una limitación terminal de ejecución: QA funcional."
        in limited_summary
    )
    assert "Ninguna etapa automatizada" not in limited_summary


def test_spanish_public_provider_stage_badge_is_fully_localized() -> None:
    from nico.comprehensive_spanish_canonical_report_v87 import (
        _translate_presentation,
    )

    assert _translate_presentation("Provider: GitHub.") == "Proveedor: GitHub."
    assert _translate_presentation(
        "PROCESSING COMPLETE · EVIDENCE LIMITED"
    ) == "PROCESAMIENTO COMPLETO · EVIDENCIA LIMITADA"
    assert _translate_presentation(
        "PROCESSING COMPLETE · AUTHORITATIVE REQUIREMENTS NOT SUPPLIED"
    ) == (
        "PROCESAMIENTO COMPLETO · REQUISITOS AUTORITATIVOS NO PROPORCIONADOS"
    )
    assert _translate_presentation("- Provider: GitHub.") == "- Proveedor: GitHub."
    assert _translate_presentation(
        "Estado: PROCESSING COMPLETE · EVIDENCE LIMITED"
    ) == "Estado: PROCESAMIENTO COMPLETO · EVIDENCIA LIMITADA"


@_isolated_direct_translation_check
def test_spanish_not_applicable_scanner_evidence_is_fully_localized() -> None:
    from nico.comprehensive_spanish_canonical_report_v87 import (
        _translate_presentation_field,
    )

    translated = _translate_presentation_field(
        "pip-audit: not applicable; No supported Python dependency manifest or "
        "source tree exists at the assessed commit; pip-audit is not applicable "
        "to this repository snapshot.",
        "evidence",
    )

    assert translated == (
        "pip-audit: no aplicable; No existe un manifiesto de dependencias de Python "
        "compatible ni un árbol de código fuente Python en el commit evaluado; "
        "pip-audit no es aplicable a esta instantánea del repositorio."
    )

    scoring = _translate_presentation_field(
        "Canonical scoring is reconciled to retained evidence without recomputing "
        "or inflating either score; evidence limitations remain explicit. Candidate "
        "volume and reviewer workload are operational review metrics and have no "
        "numeric technical-maturity or Evidence-Adjusted score effect.",
        "summary",
    )
    assert "La puntuación canónica" in scoring
    assert "puntuación ajustada por evidencia" in scoring
    assert "Canonical scoring" not in scoring


def test_spanish_canonical_localization_preserves_machine_truth_and_translates_native_copy() -> None:
    import pytest

    from nico.comprehensive_spanish_canonical_report_v87 import (
        _localize_tree,
        _render_inputs,
        _translate_presentation,
        render_spanish_markdown,
        render_spanish_pdf,
    )

    machine_truth = {
        "status": "blocked",
        "state": "unavailable",
        "execution_status": "failed",
        "presented_status": "review_required",
        "path": "apps/web/app/operations/page.tsx",
        "source_excerpt": 'if status == "FAILED":',
        "summary": (
            "Exact-commit executable source signals were analyzed without "
            "promoting comments, strings, detector definitions, examples, or tests."
        ),
    }
    localized = _localize_tree(machine_truth)
    for key in ("status", "state", "execution_status", "presented_status", "path", "source_excerpt"):
        assert localized[key] == machine_truth[key]
    assert localized["summary"].startswith(
        "Se analizaron las señales ejecutables del código fuente del commit exacto"
    )

    native_copy = (
        "No lockfile evidence was found in the captured snapshot.",
        "One or more dependency analyzers were unavailable.",
        "Workflow files at assessed commit: 40.",
        "Historical workflow, job, and deployment outcomes are retained as an unscored operational trend.",
        "The delivery-capacity score is 60% architecture maintainability and 40% immutable workflow automation.",
        "Commit, pull-request, merge, job, and deployment counts are retained as trend context and have no score effect.",
        "3 material scanner finding(s) require immediate human disposition.",
        "3 review_required scanner candidate(s) were retained by count, but their raw payloads were unavailable to the canonical finding register.",
    )
    for source in native_copy:
        translated = _translate_presentation(source)
        assert translated != source
        assert not any(
            marker in translated
            for marker in (
                "lockfile evidence",
                "dependency analyzers were unavailable",
                "Workflow files at assessed commit",
                "are retained as an unscored",
                "delivery-capacity score",
                "have no score effect",
                "scanner finding(s)",
                "scanner candidate(s)",
            )
        )

    assert _translate_presentation("Not supplied") == "No proporcionado"

    with pytest.raises(ValueError, match="missing Spanish presentation translation for summary"):
        _localize_tree(
            {
                "summary": (
                    "The newly introduced workflow summary remains pending human review."
                )
            }
        )

    raw_scanner_message = (
        "The application does not verify the token before the request is authorized."
    )
    _, localized_assessment, _, _ = _render_inputs(
        {
            "identity": {},
            "assessment": {
                "canonical_scanner_finding_register": {
                    "findings": [{"evidence": raw_scanner_message}]
                }
            },
            "stage_summaries": [],
        }
    )
    assert (
        localized_assessment["canonical_scanner_finding_register"]["findings"][0]["evidence"]
        == raw_scanner_message
    )

    collision_canonical = {
        "identity": {
            "repository": "Org/Pending",
            "run_id": "GREEN",
            "commit_sha": "abc123",
            "evidence_ledger_id": "YELLOW",
            "customer_id": "BLOCKED",
            "project_id": "UNAVAILABLE",
            "report_language": "es-MX",
        },
        "assessment": {
            "sections": [
                {
                    "id": "code_audit",
                    "label": "Code Audit",
                    "status": "green",
                    "presented_status": "green",
                    "score": 100,
                    "presented_score": 100,
                    "summary": "Exact-commit sampled code signals and repository structure were reviewed.",
                    "evidence": [],
                    "findings": [],
                    "unavailable": [],
                }
            ],
            "maturity_signal": {},
        },
        "stage_summaries": [],
    }
    collision_markdown = render_spanish_markdown(collision_canonical)
    collision_pdf, _ = render_spanish_pdf(collision_canonical)
    from pypdf import PdfReader
    import io

    collision_pdf_text = "\n".join(
        page.extract_text() or ""
        for page in PdfReader(io.BytesIO(collision_pdf)).pages
    )
    for literal in (
        "Org/Pending",
        "GREEN",
        "YELLOW",
        "BLOCKED",
        "UNAVAILABLE",
    ):
        assert literal in collision_markdown
    for literal in (
        "Org/Pending",
        "GREEN",
        "BLOCKED",
        "UNAVAILABLE",
    ):
        assert literal in collision_pdf_text
    assert "VERDE" in collision_markdown
    assert "VERDE" in collision_pdf_text


@_isolated_direct_translation_check
def test_spanish_scanner_limitations_localize_the_production_truth_contract() -> None:
    import pytest

    from nico.comprehensive_spanish_canonical_report_v87 import _localize_tree
    from nico.comprehensive_spanish_current_copy_worker_v98 import (
        install_comprehensive_spanish_current_copy_worker_v98,
    )

    # Bind the current production worker explicitly so this assertion cannot
    # depend on which localization compatibility module pytest imported first.
    install_comprehensive_spanish_current_copy_worker_v98()

    source = {
        "summary": (
            "Technical maturity remains based on exact-commit technical controls. "
            "Evidence-Adjusted readiness is 93/100 versus technical maturity 93/100. "
            "NICO retains 639 review-required candidates and 0 confirmed material "
            "findings as explicit review context. Candidate volume, clustering and "
            "reviewer workload do not change numeric security or readiness scores."
        ),
        "evidence": [
            (
                "Candidate volume and reviewer workload are operational review metrics "
                "and have no numeric technical-maturity or Evidence-Adjusted score effect."
            ),
            (
                "pip-audit: status=unavailable; exact_commit_match=True; "
                "verified_complete=False; findings=0; artifact_hash=unavailable"
            ),
            (
                "semgrep: status=completed; current_run=True; exact_commit_match=True; "
                "verified_complete=True; findings=2; artifact_hash=abc123"
            ),
            (
                "scanner_execution_records[0].failure_reason: pip-audit is not "
                "installed in the worker image."
            ),
            "Workflow outcome classes: No classified workflow outcomes retained.",
            "Historical genuine-failure rate: None",
        ],
        "findings": [
            "Actionable hotspot verified/report.py:10 · verified · complexity 40."
        ],
        "unavailable": [
            (
                "pip-audit exact-SHA evidence remains completed: "
                "completion requirements were not met"
            ),
            (
                "semgrep exact-SHA evidence remains failed: status=failed; "
                "current_run_not_proven; execution_not_observed_for_this_report; "
                "exact_commit_match_not_proven; scanner_verification_not_proven; "
                "complete_artifact_capture_not_proven; artifact_hash_missing; "
                "full_git_history_not_verified"
            ),
        ]
    }

    localized = _localize_tree(source)

    assert localized["summary"] == (
        "La madurez técnica sigue basándose en controles técnicos del commit exacto. "
        "La puntuación técnica ajustada por evidencia es 93/100 frente a una madurez técnica "
        "de 93/100. NICO conserva 639 candidatos que requieren revisión y 0 hallazgos "
        "materiales confirmados como contexto explícito de revisión. El volumen de "
        "candidatos, la agrupación y la carga de trabajo de revisión no modifican las "
        "puntuaciones numéricas de los controles técnicos."
    )
    assert localized["evidence"] == [
        (
            "El volumen de candidatos y la carga de trabajo del revisor son métricas "
            "operativas de revisión y no tienen efecto numérico sobre la madurez "
            "técnica ni sobre la puntuación ajustada por evidencia."
        ),
        (
            "pip-audit: estado=no disponible; coincidencia_commit_exacto=sí; "
            "verificación_completa=no; hallazgos=0; hash_artefacto=no disponible"
        ),
        (
            "semgrep: estado=completada; ejecución_actual=sí; "
            "coincidencia_commit_exacto=sí; verificación_completa=sí; hallazgos=2; "
            "hash_artefacto=abc123"
        ),
        (
            "scanner_execution_records[0].failure_reason: pip-audit no "
            "está instalado en la imagen del entorno de ejecución."
        ),
        (
            "Clases de resultados de los flujos de trabajo: no se conservaron "
            "resultados clasificados."
        ),
        "Tasa histórica de fallos reales: no disponible",
    ]
    assert localized["findings"] == [
        "Punto crítico accionable verified/report.py:10 · verified · complejidad 40."
    ]
    assert localized["unavailable"] == [
        (
            "La evidencia de pip-audit para el SHA exacto permanece completada: "
            "no se cumplieron los requisitos de finalización"
        ),
        (
            "La evidencia de semgrep para el SHA exacto permanece fallida: "
            "estado=fallida; no se demostró que perteneciera a la ejecución actual; "
            "no se observó la ejecución para este informe; no se demostró la "
            "coincidencia con el commit exacto; no se demostró la verificación del "
            "analizador; no se demostró la captura completa del artefacto; falta el "
            "hash del artefacto; no se verificó el historial Git completo"
        ),
    ]
    assert "pip-audit" in localized["unavailable"][0]
    assert "semgrep" in localized["unavailable"][1]

    technical_failures = _localize_tree(
        {
            "unavailable": [
                (
                    "bandit exact-SHA evidence remains failed: Bandit CSV output "
                    "could not be parsed: ValueError"
                ),
                (
                    "gitleaks exact-SHA evidence remains failed: Gitleaks report "
                    "could not be parsed as JSON."
                ),
                "semgrep exact-SHA evidence remains failed: Tool timed out.",
                (
                    "semgrep exact-SHA evidence remains failed: "
                    "status=failed due to timeout"
                ),
                "semgrep exact-SHA evidence remains failed: status=fatal",
            ]
        }
    )["unavailable"]
    assert all("detalle técnico original:" in value for value in technical_failures)
    assert "Bandit CSV output could not be parsed: ValueError" in technical_failures[0]
    assert "Gitleaks report could not be parsed as JSON." in technical_failures[1]
    assert "Tool timed out." in technical_failures[2]
    assert "detalle técnico original:" in technical_failures[3]
    assert "status=failed due to timeout" in technical_failures[3]
    assert "detalle técnico original:" in technical_failures[4]
    assert "status=fatal" in technical_failures[4]

    with pytest.raises(ValueError, match="missing Spanish scanner status translation"):
        _localize_tree(
            {
                "unavailable": [
                    "semgrep exact-SHA evidence remains new_status: technical detail"
                ]
            }
        )


def test_spanish_localizes_authoritative_ci_history_categories_and_empty_history() -> None:
    from nico.ci_history_classification_v1 import classify_workflow_history
    from nico.comprehensive_spanish_canonical_report_v87 import _localize_tree
    from nico.phase5_report_truth_v2 import (
        install_phase5_report_truth_v2,
        reconcile_phase5_report_truth,
    )

    install_phase5_report_truth_v2()

    def assessment() -> dict[str, Any]:
        return {
            "maturity_signal": {"score": 85, "presented_score": 85},
            "canonical_evidence_adjusted_score": 85,
            "sections": [
                {
                    "id": section_id,
                    "label": section_id,
                    "score": 85,
                    "evidence": [],
                    "findings": [],
                    "unavailable": [],
                }
                for section_id in (
                    "dependency_health",
                    "secrets_review",
                    "static_analysis",
                    "ci_cd",
                    "architecture_debt",
                )
            ],
            "findings_register": [],
            "human_review_required": True,
            "client_ready": False,
        }

    classified_runs = [
        {"id": 1, "name": "CI", "status": "queued", "conclusion": "", "event": "push"},
        {"id": 2, "name": "CI", "status": "completed", "conclusion": "neutral", "event": "push"},
        {"id": 3, "name": "CI superseded", "status": "completed", "conclusion": "cancelled", "event": "push"},
        {"id": 4, "name": "CI manual", "status": "completed", "conclusion": "cancelled", "event": "push"},
        {"id": 5, "name": "CI", "status": "completed", "conclusion": "cancelled", "event": "push"},
        {"id": 6, "name": "CI", "status": "completed", "conclusion": "success", "event": "push"},
        {"id": 7, "name": "CI", "status": "completed", "conclusion": "failure", "event": "push"},
        {"id": 8, "name": "CI", "status": "completed", "conclusion": "stale", "event": "push"},
        {"id": 9, "name": "CI", "status": "completed", "conclusion": "", "event": "push"},
    ]

    expected = (
        (
            [],
            [
                "Clases de resultados de los flujos de trabajo: no se conservaron resultados clasificados.",
                "Tasa histórica de fallos reales: no disponible",
            ],
        ),
        (
            classified_runs,
            [
                "Clases de resultados de los flujos de trabajo: activas no históricas=1; "
                "cancelaciones esperadas o sin clasificar=1; fallos reales=1; fallos de "
                "infraestructura=1; cancelaciones manuales=1; neutrales u omitidas=1; "
                "exitosas=1; cancelaciones sustituidas=1; desconocidas que requieren "
                "revisión=1.",
                "Tasa histórica de fallos reales: 0.5",
            ],
        ),
    )
    for runs, expected_evidence in expected:
        summary = classify_workflow_history(runs)
        result = reconcile_phase5_report_truth(
            assessment(),
            {"repository_and_delivery_evidence": {"ci": summary}},
        )
        ci_section = next(
            section for section in result["sections"] if section["id"] == "ci_cd"
        )
        classification_evidence = [
            value
            for value in ci_section["evidence"]
            if value.startswith(
                ("Workflow outcome classes:", "Historical genuine-failure rate:")
            )
        ]
        assert _localize_tree({"evidence": classification_evidence})["evidence"] == expected_evidence


@_isolated_direct_translation_check
def test_spanish_localizes_reachable_unavailable_evidence_contracts() -> None:
    import pytest

    from nico.comprehensive_spanish_canonical_report_v87 import (
        _localize_tree,
        _translate_presentation_field,
    )
    from nico.full_assessment_ci_evidence import _safe_note as ci_safe_note
    from nico.full_assessment_complexity_evidence import collect_complexity_evidence
    from nico.full_assessment_complexity_repository import (
        _safe_note as complexity_safe_note,
    )
    from nico.full_assessment_repository_evidence import _safe_api_note

    base_collect_complexity_evidence = getattr(
        collect_complexity_evidence,
        "__wrapped__",
        collect_complexity_evidence,
    )
    js_note = next(
        note
        for note in base_collect_complexity_evidence(
            {"src/verified.ts": "export function verified() { return true; }"}
        )["unavailable_data_notes"]
        if note.startswith("JavaScript and TypeScript complexity uses")
    )
    repository_notes = [
        _safe_api_note(label, error)
        for label in (
            "Repository metadata",
            "Repository file-profile evidence",
            "Workflow file evidence",
            "Commit history",
            "Pull-request history",
            "Workflow-run history",
        )
        for error in ("404 missing", "403 forbidden", "429 rate limit", "500 server")
    ]
    ci_notes = [
        ci_safe_note(label, error)
        for label in (
            "Workflow jobs for run 42",
            "GitHub deployment evidence",
            "Deployment status for 77",
        )
        for error in ("404 missing", "403 forbidden", "429 rate limit", "500 server")
    ]
    source = {
        "unavailable": [
            js_note,
            (
                "TypeScript compiler AST evidence was unavailable for this run; "
                "JavaScript and TypeScript values use bounded lexical fallback and "
                "remain review-limited."
            ),
            "1 source parser limitation(s) were retained in the architecture evidence.",
            "No eligible first-party source files were present in the exact-SHA source profile.",
            (
                "Scanner evidence is not client-ready until every required scanner "
                "completes and every redacted raw artifact is retained."
            ),
            "No workflow files were present in the captured repository snapshot.",
            (
                "Captured-commit collection reached its bounded runtime; remaining "
                "files are unavailable for this run."
            ),
            (
                "2 captured-commit profile item(s) were unavailable; complexity "
                "coverage is limited to readable sampled files."
            ),
            (
                "1 repository profile item(s) were unavailable; complexity coverage "
                "is limited to readable sampled files."
            ),
            (
                "1 Python source file(s) could not be parsed and were excluded from "
                "complexity metrics."
            ),
            "No eligible source files were present in the authorized repository text-file sample.",
            (
                "Scanner candidates are separated from confirmed material findings. "
                "They remain human-review work and affect assurance only until disposition."
            ),
            "Workflow jobs for run 42 were returned without a jobs list.",
            "GitHub deployment evidence was returned without a deployment list.",
            (
                "OSV lookup skipped because no exact normalized dependency versions "
                "were available from the inspected manifests."
            ),
            "OSV lookup did not complete within the bounded dependency-review window.",
            (
                "OSV lookup returned HTTP 429; dependency vulnerability status is "
                "incomplete."
            ),
            "OSV lookup returned a non-JSON response.",
            "OSV lookup unavailable: HTTPSConnectionPool read timed out",
            (
                "Exact-SHA source archive profiling was unavailable: TimeoutError. "
                "Existing bounded file evidence remains visible."
            ),
            (
                "Exact-SHA source archive was unavailable because the snapshot commit "
                "was missing."
            ),
            (
                "bandit exact-SHA evidence remains unavailable: bandit is not "
                "installed in the worker image."
            ),
            *repository_notes,
            *ci_notes,
            *(complexity_safe_note(error) for error in (
                "404 missing",
                "403 forbidden",
                "429 rate limit",
                "500 server",
            )),
        ],
        "evidence": [
            (
                "OSV returned 2 vulnerability record(s) for "
                "PyPI:verified-package@1.2.3: GHSA-1, CVE-2."
            ),
            (
                "OSV returned 1 vulnerability record(s) for "
                "npm:@scope/verified@2.0.0: GHSA-3."
            ),
            "OSV returned no vulnerability records for 1 pinned dependency query/queries.",
            "Workflow jobs for run 123 were unavailable through the GitHub API.",
            (
                "repository_evidence.unavailable_data_notes[0]: No workflow files "
                "were present in the captured repository snapshot."
            ),
            (
                "technical_analysis.complexity.unavailable_data_notes[2]: 1 Python "
                "source file(s) could not be parsed and were excluded from complexity metrics."
            ),
            (
                "snapshot.guardrail: All repository file evidence and scanner execution "
                "for this run must use this exact commit SHA or be marked unavailable."
            ),
        ],
    }

    localized = _localize_tree(source)
    rendered = "\n".join((*localized["unavailable"], *localized["evidence"]))

    for english in (
        " was unavailable ",
        "Workflow jobs for run",
        "OSV lookup ",
        "OSV returned ",
        "could not be parsed",
        "No workflow files were present",
        "Scanner candidates are separated",
    ):
        assert english not in rendered
    assert "PyPI:verified-package@1.2.3" in rendered
    assert "GHSA-1, CVE-2" in rendered
    assert "repository_evidence.unavailable_data_notes[0]" in rendered
    assert "technical_analysis.complexity.unavailable_data_notes[2]" in rendered
    assert "snapshot.guardrail" in rendered
    assert "All repository file evidence and scanner execution" not in rendered
    assert "Se conservó 1 limitación del analizador" in rendered
    assert "1 elemento del perfil del repositorio no estaba disponible" in rendered

    identity_collisions = (
        (
            "OSV returned 1 vulnerability record(s) for "
            "npm:is-not@1.0.0: GHSA-identity.",
            "evidence",
            "npm:is-not@1.0.0",
        ),
        (
            "Decompose the highest-complexity modules first, beginning with "
            "should-not, and add characterization tests plus CI complexity thresholds.",
            "recommendation",
            "should-not",
        ),
        (
            "Actionable hotspot src/should-not.py:10 · should-not · complexity 40.",
            "findings",
            "src/should-not.py:10 · should-not",
        ),
        (
            "Captured-commit file should-not was unavailable through the GitHub API.",
            "unavailable",
            "should-not",
        ),
    )
    for original, key, protected_literal in identity_collisions:
        translated = _translate_presentation_field(original, key)
        assert translated != original
        assert protected_literal in translated

    assert _translate_presentation_field(
        (
            "Source-reviewed analyzer dispositions: 1 bounded nonblocking record(s); "
            "full rationale retained in canonical JSON."
        ),
        "evidence",
    ).startswith(
        "Disposiciones de analizadores revisadas en el código fuente: 1 registro "
        "acotado no bloqueante"
    )

    for malformed in (
        "Workflow outcome classes: success=2. Additional context",
        "Historical genuine-failure rate: pending review",
        "Captured-commit root listing unavailable.",
        "1 captured-commit profile item(s) unavailable.",
        "1 Python source file(s) unavailable.",
        "Exact-SHA source archive profiling unavailable.",
        "repository_evidence.unavailable_data_notes[0] unavailable.",
        "snapshot.guardrail unavailable.",
        "Actionable hotspot src/foo.py:10",
        "Actionable production/report hotspots: 2.",
    ):
        with pytest.raises(ValueError, match="unrecognized Spanish presentation contract"):
            _translate_presentation_field(malformed, "evidence")


def test_spanish_localizes_generated_premium_executive_risk_copy() -> None:
    from nico.comprehensive_executive_risk_truth_v7 import (
        reconcile_executive_risk_truth,
    )
    from nico.comprehensive_premium_synthesis_v6 import polish_assessment
    from nico.comprehensive_spanish_canonical_report_v87 import _localize_tree

    categories = (
        "architecture",
        "evidence",
        "static",
        "dependency",
        "secret",
        "ci_cd",
        "code",
    )
    findings = [
        {
            "finding_id": f"FINDING-{index}",
            "category": category,
            "title": f"{category} source finding",
            "location": (
                "apps/web/app/verified.tsx:10"
                if category == "architecture"
                else f"apps/web/app/{category}.tsx:10"
            ),
            "priority": "P1",
            "confidence": "high",
            "evidence": "verified=true; severity=high",
            "impact": "Source impact retained in canonical truth.",
            "recommendation": "Source recommendation retained in canonical truth.",
        }
        for index, category in enumerate(categories)
    ]
    assessment = reconcile_executive_risk_truth(
        polish_assessment(
            {
                "sections": [{"id": "static_analysis", "score_value": 87}],
                "findings_register": findings,
                "maturity_signal": {},
            }
        )
    )

    localized = _localize_tree(assessment)
    risks = localized["executive_risk_register"]
    titles = {item["title"] for item in risks}

    assert "Complejidad concentrada en el frontend" in titles
    assert "El aseguramiento del análisis estático sigue limitado por revisión" in titles
    architecture = next(
        item
        for item in risks
        if item["title"] == "Complejidad concentrada en el frontend"
    )
    assert architecture["impact"].startswith(
        "Los módulos grandes y con muchas ramificaciones"
    )
    assert architecture["recommendation"].startswith(
        "Descomponer primero los módulos de mayor complejidad"
    )
    assert "verified" in architecture["recommendation"]
    assert "verificada" not in architecture["recommendation"]


def test_spanish_localizes_production_premium_roadmap_contract() -> None:
    from nico.comprehensive_spanish_canonical_report_v87 import (
        _looks_like_untranslated_english,
        _translate_presentation_field,
    )

    cases = {
        "impact": (
            "Assurance is constrained; no client defect is inferred.",
        ),
        "objective": (
            "Close evidence-integrity and release-reliability gaps before expanding client use.",
            "Eliminate worker resource failures, complete required analyzers, and retain exact finding locations without secret leakage.",
            "Reduce concentrated technical debt and make requirements traceable to acceptance evidence.",
            "Reduce concentrated complexity and duplicate logic while preserving behavior through characterization tests.",
            "Prove the complete operating model through telemetry, recovery evidence, and authorized external pilots.",
            "Validate user journeys, incident recovery, performance, and report usefulness on an authorized external repository.",
        ),
        "title": (
            "Classify and reduce CI/CD non-success history",
            "Decompose the highest-complexity hotspots",
        ),
        "acceptance_criteria": (
            "Bandit, Semgrep, Gitleaks, and TruffleHog complete twice against one exact SHA",
            "Every candidate has category, tool, severity, and safe location",
            "All retained non-success runs are cause-classified",
            "Recurring failure classes have owners and fixes",
            "Two consecutive acceptance windows meet the approved success threshold",
            "Top hotspots are split into bounded modules",
            "Target complexity and nesting thresholds pass",
            "Every committed requirement has an owner and acceptance test",
            "Express and Comprehensive complete on the pilot repository",
            "Backup/restore and restart recovery evidence is retained",
            "Reviewer approves or rejects the immutable package",
        ),
        "description": (
            "No client-specific labor rates, revenue, incident cost, or contract-penalty inputs were supplied.",
        ),
    }

    for key, values in cases.items():
        for source in values:
            translated = _translate_presentation_field(source, key)
            assert translated != source
            assert not _looks_like_untranslated_english(translated)


def test_terminal_spanish_report_localizes_current_scanner_ci_and_complexity_truth() -> None:
    from nico import phase6_canonical_truth_v2 as phase6_canonical
    from nico import phase6_final_remediation_v1 as phase6_final
    from nico.ci_history_classification_v1 import classify_workflow_history
    from nico.comprehensive_retained_scanner_evidence_v1 import compact_scanner_records
    from nico.comprehensive_spanish_canonical_report_v87 import _render_inputs
    from nico.phase5_report_truth_v2 import (
        install_phase5_report_truth_v2,
        reconcile_phase5_report_truth,
    )

    commit_sha = "a" * 40
    tools = (
        "pip-audit",
        "npm-audit",
        "osv-scanner",
        "bandit",
        "semgrep",
        "eslint",
        "typescript",
        "gitleaks",
        "trufflehog",
    )
    scanner_results = [
        {
            "tool": tool,
            "status": "completed",
            "target_commit_sha": commit_sha,
            "verified_for_this_report": True,
            "output_capture_complete": True,
            "raw_artifact_capture_complete": True,
            "raw_artifact_retention_complete": True,
            "returncode_valid": True,
            "timed_out": False,
            "output_truncated": False,
            "current_run": True,
            "execution_observed_for_this_report": True,
            "scans_git_history": tool in {"gitleaks", "trufflehog"},
            "full_history_verified": tool in {"gitleaks", "trufflehog"},
            "artifact_hash": "b" * 64,
            "findings": [],
        }
        for tool in tools
    ]
    finding_summary = {
        "by_tool": {
            tool: {
                "raw": 0,
                "material": 0,
                "review_required": 0,
                "approved_or_nonblocking": 0,
                "excluded_test_only": 0,
            }
            for tool in tools
        }
    }
    raw_scanner_artifact = {
        "scan_id": "scan",
        "scanner_results": scanner_results,
        "finding_summary": finding_summary,
    }
    install_phase5_report_truth_v2()
    ci_history = classify_workflow_history(
        [
            {"id": 1, "name": "CI", "status": "completed", "conclusion": "success"},
            {"id": 2, "name": "CI", "status": "completed", "conclusion": "failure"},
            {
                "id": 3,
                "name": "CI superseded",
                "status": "completed",
                "conclusion": "cancelled",
            },
        ]
    )
    stage_results = {
        "immutable_repository_snapshot": {"commit_sha": commit_sha},
        "repository_and_delivery_evidence": {
            "repository_evidence": {
                "workflow_evidence": {"classified_history": ci_history}
            },
        },
        "dependency_security_static_analysis": {
            "status": "complete",
            "commit_sha": commit_sha,
            "scan_id": "scan",
            "summary": (
                "Dependency, static-analysis, secret, TypeScript, and history-aware "
                "scanner output was verified against the immutable commit."
            ),
            "scanner": {
                "scan_id": "scan",
                "status": "complete",
                "snapshot_match": True,
                "actual_commit_sha": commit_sha,
                "tools_requested": list(tools),
                "tools_run": list(tools),
                "unavailable_tools": [],
                "failed_tools": [],
                "timed_out_tools": [],
                "finding_summary": finding_summary,
            },
            "evidence": {
                "scan_id": "scan",
                "snapshot_match": True,
                "actual_commit_sha": commit_sha,
                "tools_run": list(tools),
                "raw": 0,
                "material": 0,
                "review": 0,
                "excluded": 0,
            },
            "unavailable_data_notes": [],
            "scanner_execution_records": compact_scanner_records(
                raw_scanner_artifact,
                commit_sha=commit_sha,
            ),
            "scanner_artifact_retention": {
                "record_count": len(tools),
                "verified_record_count": len(tools),
                "compact_records_only": True,
            },
        },
        "ci_cd_architecture_complexity_velocity": {
            "commit_sha": commit_sha,
            "all_required_checks_green": False,
            "complexity": {
                "high_complexity_functions": 2,
                "functions_measured": 2,
                "complexity_score": 60,
                "hotspots": [
                    {
                        "path": "nico/report.py",
                        "line": 10,
                        "name": "build_report",
                        "cyclomatic_complexity": 44,
                    },
                    {
                        "path": "tests/test_report.py",
                        "line": 5,
                        "name": "test_report",
                        "cyclomatic_complexity": 55,
                    },
                ],
            },
        },
    }
    assessment = {
        "commit_sha": commit_sha,
        "sections": [
            {
                "id": section_id,
                "label": section_id,
                "score": 80,
                "presented_score": 80,
                "score_value": 80,
                "evidence": [],
                "findings": [],
                "unavailable": [],
            }
            for section_id in (
                "dependency_health",
                "secrets_review",
                "static_analysis",
                "ci_cd",
                "architecture_debt",
            )
        ],
        "findings_register": [],
        "maturity_signal": {"score": 80, "presented_score": 80},
    }

    assessment = reconcile_phase5_report_truth(assessment, stage_results)
    assessment = phase6_final.reconcile_assessment(assessment, stage_results)
    assessment = phase6_canonical.reconcile_assessment_v2(
        assessment,
        stage_results,
    )
    _, localized, _, _ = _render_inputs(
        {
            "identity": {"report_language": "es-MX"},
            "assessment": assessment,
            "stage_summaries": [],
        }
    )

    sections = {item["id"]: item for item in localized["sections"]}
    assert "pip-audit" in localized["evidence_health_summary"]["completed_scanners"]
    assert not any(
        "pip-audit exact-SHA" in item or "completion requirements" in item
        for item in sections["dependency_health"]["unavailable"]
    )
    assert "Las cancelaciones se excluyen de la tasa de fallos reales." in (
        sections["ci_cd"]["evidence"]
    )
    assert any(
        item.startswith(
            "Estado de las verificaciones requeridas del commit evaluado: no verde"
        )
        for item in sections["ci_cd"]["evidence"]
    )
    assert any(
        item.startswith("Punto crítico accionable nico/report.py:10")
        for item in sections["architecture_debt"]["findings"]
    )


def test_same_canonical_package_has_exact_spanish_publication_parity() -> None:
    """Exercise both locales through the terminal production report stack."""

    # Diagnose only the original known PDF runtime; do not render on drift.
    from importlib.metadata import PackageNotFoundError, version

    expected_pdf_runtime = {"pytest": "9.1.1", "reportlab": "5.1.0",
                            "Pillow": "13.0.0", "pypdf": "6.21.4"}
    try:
        matches = all(version(name) == pin for name, pin in expected_pdf_runtime.items())
    except PackageNotFoundError:
        matches = False
    assert sys.version_info[:3] == (3, 11, 18) and matches, "V87-RUNTIME-LOCK-MISMATCH"

    repository_root = Path(__file__).resolve().parents[1]
    script = r'''
import base64
import copy
import hashlib
import html
import io
import re

from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from tests.test_comprehensive_report_package_v2 import _package as rich_package
from tests.test_phase9_comprehensive_report_integration_v1 import _result as phase9_result
from tests.test_v2_premium_report_renderer import _package as small_package
from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
from nico.phase9_comprehensive_report_integration_v1 import finalize_report_package
from nico.comprehensive_spanish_client_surface_localization_v86 import (
    install_comprehensive_spanish_client_surface_localization_v86,
)


install_comprehensive_spanish_client_surface_localization_v86()

# E2 replaces unsupported empty-control 0/0 text with explicitly unmeasured
# evidence. Fixed-fixture before/after exports differ only in that CI boundary
# and its derived artifact digests; page and semantic parity checks stay active.
# Source-table CSS changes HTML bytes and their printed manifest hash only.
# Report-repair goldens include readable nested roadmap summaries/aliases and current
# lifecycle guidance. D7 retains detailed stage/work evidence that title-only
# composition previously dropped, with repeated continuation headings. Markdown
# and HTML fingerprints are unchanged; PDF totals and matching bilingual bookmarks
# now include those retained pages. Exact English before/after equality, bilingual semantic
# parity, finding references, and all page-count gates remain active.
# Reader-label repair: fixed-condition outputs differ only in the owned timeout
# label and exact companion digests. All semantic and pagination assertions remain.
# Bitcoin truth-stress differential: baseline193b reproduces the prior goldens.
# Candidate changes are the required/applicability-unproven scanner summaries,
# empty-population review status, adjacent source/security assurance and dependent
# artifact hashes. Finding content and page counts remain unchanged.
# Terminal CSV truth retention: isolated base554c11b reproduces the prior goldens.
# Only the printed evidence_csv digest changes in small/phase9 PDF manifests;
# Markdown, HTML, every other PDF text byte and all page counts remain unchanged.
# REPORT-6: exact base aac6b1b reproduces the prior three goldens. The candidate
# adds only the canonical assurance paragraph beside Markdown/HTML headline
# scores. PDF text changes only its two dependent artifact hashes; canonical
# assessment truth and every page-count/parity/approval assertion remain intact.
# PR1685 differential: exact f9c2 baseline reproduces the previous goldens.
# The corrected composer removes only the secondary identity-only legacy cover
# from small/rich PDFs; all substantive pages survive unchanged except page labels.
# Their contents and bookmarks shift by one page and remove that cover entry.
# Markdown/HTML and all phase9 English bytes remain identical. Bilingual semantic,
# page-boundary, manifest, repeat-render and human-gate assertions remain active.
# Briefing findings now share the repeating evidence table. PDF drawing bytes
# change; Markdown/HTML, page counts, semantic parity and approval gates do not.
# Status-record wording: exact base 611f7654 reproduces the prior three goldens.
# Fixed-fixture English/Spanish exports differ only in the status-record label,
# its explanatory note, and derived artifact digests (plus PDF line wrapping).
# Scores, findings, approval state, bookmarks and page counts remain unchanged;
# every semantic, layout, manifest and repeat-render assertion below stays active.
# PR1774 differential: exact a71ea0ff reproduces all prior goldens. The new
# compact register retains every acceptance/verification/exit criterion, with
# readable type and ID-bound headings; roadmap previews disclose retained scope.
# Small/phase9 Markdown and HTML gain the retained exit criteria. PDF text changes
# are those criteria, preview labels, layout wrapping, and derived artifact hashes.
# Rich Markdown/HTML are unchanged. All page counts and bookmarks are unchanged;
# exact fingerprints, bilingual truth/layout/manifest and repeat-render gates stay active.
# Combined PR1820/PR1821 differential against exact 2630076: only rich contents
# pages 2-3 and the final two manifest/approval page streams change. Markdown,
# HTML, body evidence, truth, outlines and page counts remain unchanged.
# Score-explanation differential against a7bb8fd: existing headings, outlines,
# evidence, scores, gates and page counts are identical. Only the literal-safe
# explanation and dependent artifact hashes change. All assertions remain active.
# Exact base/current comparison: only page 19 gains the required Bandit 1/2
# repeatability disclosure; Markdown, HTML, page counts and all other fixtures
# are unchanged. Keep structural, manifest, identity and bilingual assertions.
SMALL_ENGLISH_GOLDEN = {'markdown': ('dcb9df14bf3657b39b701d1a9d1a85439a7ef33b90c68be56af50d597572bf8e', 19729), 'html': ('e9c24a9426fb4d6a185909b7d29341f61b7d82107e4da6d4d099b1e5137474b9', 24142), 'pdf_base64': ('24aac15654a63f0cea6cdd040eff6c2f043b3a67e39f2185209f599d741c75d1', 185972), 'pdf_sha256': '13b8ac54713fce18d667d79ec8dd2eeec8aca75b36257cb92668733714754d1c', 'page_count': 22}
# PR1779: isolated 644b -> 82315628 rich EN/es comparison preserves Markdown,
# HTML, all 47 page texts/drawing streams/media boxes, canonical truth and gates.
# Only phase 3 moves from summary page 5 to canonical Functional QA page 26;
# the other 37 outline entries are identical. Only its PDF fingerprints change.
RICH_ENGLISH_GOLDEN = {'markdown': ('669b5b8ef2717f5d568e2bdeb3737f5cce0054884f052a13ee43e0f295c49c20', 21220), 'html': ('2c79058c4e8dd9d4ca82aac1a2ba72e9c39546f53f0233a6e08e450c6a8dae7e', 25927), 'pdf_base64': ('7de91a00cd34e005f8db4a08043a03ac4c479fa3d2fbc9e9467a443b2837a0ee', 289532), 'pdf_sha256': 'cee8c797d858ba6311010578b8be4fd07212330cbf25549543c26d86e12ccd68', 'page_count': 47}
# PR1816 differential against exact 42e9bd5b reproduces the prior golden.
# Only scorecard page 6 drawing streams/text wrapping change in both languages;
# Markdown, HTML, all other page streams, media boxes, page counts and outlines
# remain identical. Full scorecard text now wraps within its columns.
PHASE9_ENGLISH_GOLDEN = {'markdown': ('f28032d5bc00d7636ae4b71b1418502e5dd2254102f2a991b86a90b10b298d8e', 19809), 'html': ('f663b589cb9bbdb2946a61ce1e96df191ca8bc5bdee5cff5082b160f032467db', 24203), 'pdf_base64': ('7ca2a3d2d8a09c6ee22d22e46ba7c54881f0969bb8571338cddf314a59508cc6', 184468), 'pdf_sha256': '304510c619a48f797cb5daac8cd73b8b2be4eab4a839905b1ead2d3d8ccc032c', 'page_count': 22}

SPANISH_OUTLINE = {
    "Functional QA": "QA funcional",
    "Platform Parity": "Paridad de plataformas",
    "Requirements Traceability": "Trazabilidad de requisitos",
    "Stakeholder and Business Alignment": "Alineación comercial y de partes interesadas",
    "Six-Month Roadmap": "Hoja de ruta de seis meses",
    "Staffing, Sequencing, and Cost": "Personal, secuencia y costo",
    "Four-Phase Assessment Program": "Programa de evaluación en cuatro fases",
    "Automated Technical Triage": "Triaje técnico automatizado",
    "Human Review by Exception": "Revisión humana por excepción",
    "Broader Professional Assessment": "Evaluación profesional ampliada",
    "Approval and Client Delivery": "Aprobación y entrega al cliente",
    "Table of Contents": "Índice",
    "Comprehensive Technical Assessment": "Evaluación Técnica Integral",
    "Executive Decision Brief": "Resumen ejecutivo para decisiones",
    "Priority Constraints and Decision Risks": "Restricciones prioritarias y riesgos de decisión",
    "Canonical Technical Scorecard": "Cuadro de puntuación técnica",
    "Code Audit": "Auditoría de código",
    "Dependency / Library Ecosystem": "Ecosistema de dependencias y bibliotecas",
    "Secrets Exposure Review": "Revisión de exposición de secretos",
    "Static Analysis": "Análisis estático",
    "CI/CD Analysis": "Análisis de CI/CD",
    "Architecture & Technical Debt": "Arquitectura y deuda técnica",
    "Velocity / Complexity": "Velocidad y complejidad",
    "Repository and Delivery Evidence": "Evidencia del repositorio y de entrega",
    "Evidence Reconciliation and Scoring": "Conciliación y puntuación de evidencia",
    "Architecture and Data Flow": "Arquitectura y flujo de datos",
    "Developer Delivery Process": "Proceso de entrega de desarrollo",
    "Historical Trends and Change Failure": "Tendencias históricas y fallos de cambio",
    "Authorization and Scope": "Autorización y alcance",
    "Dependency, Security, and Static Analysis": "Dependencias, seguridad y análisis estático",
    "CI/CD, Architecture, Complexity, and Velocity": "CI/CD, arquitectura, complejidad y velocidad",
    "Risk Reduction and Executive Briefing": "Reducción de riesgo y resumen ejecutivo",
    "CI/CD Operational Readiness and Historical Health": "Preparación operativa y salud histórica de CI/CD",
    "Compact Finding and Remediation Register": "Registro compacto de hallazgos y remediación",
    "Complete Exact-Source Index": "Índice completo de fuentes exactas",
    "Client Evidence Summary": "Resumen de evidencia del cliente",
    "Human Review and Acceptance Gate": "Puerta de revisión humana y aceptación",
    "Client Artifact Manifest": "Manifiesto de artefactos del cliente",
    "Human Review and Exact-Artifact Approval Record": "Registro de revisión humana y aprobación de artefactos exactos",
}


PHASE_OUTLINE_TITLES = {
    "Four-Phase Assessment Program",
    "Automated Technical Triage",
    "Human Review by Exception",
    "Broader Professional Assessment",
    "Approval and Client Delivery",
}


def render(package):
    result = rebuild_client_artifacts(copy.deepcopy(package))
    pdf = base64.b64decode(result["pdf_base64"])
    reader = PdfReader(io.BytesIO(pdf))
    pages = [page.extract_text() or "" for page in reader.pages]
    return result, reader, pages


def render_phase9(package):
    result = finalize_report_package(copy.deepcopy(package))["report_package"]
    pdf = base64.b64decode(result["pdf_base64"])
    reader = PdfReader(io.BytesIO(pdf))
    pages = [page.extract_text() or "" for page in reader.pages]
    return result, reader, pages


def rich_input(language):
    canonical = copy.deepcopy(rich_package()["report_package"]["json"])
    generated_at = "2026-08-04T16:15:00Z"
    canonical.update(
        {
            "report_language": language,
            "locale": language,
            "generated_at": generated_at,
            "generation_timestamp": generated_at,
        }
    )
    canonical["identity"].update(
        {"report_language": language, "generated_at": generated_at}
    )
    canonical["assessment"]["report_language"] = language
    return {"json": canonical}


def phase9_input(language):
    package = copy.deepcopy(phase9_result())
    canonical = package["report_package"]["json"]
    canonical.update({"report_language": language, "locale": language})
    canonical["identity"].update(
        {"report_language": language, "locale": language}
    )
    canonical["assessment"].update(
        {"report_language": language, "locale": language}
    )
    return package


def fingerprint(result):
    output = {}
    for field in ("markdown", "html", "pdf_base64"):
        value = result[field]
        output[field] = (hashlib.sha256(value.encode("utf-8")).hexdigest(), len(value))
    output["pdf_sha256"] = result["pdf_sha256"]
    output["page_count"] = result["pdf_page_count"]
    return output


def markdown_signature(markdown):
    output = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            continue
        heading = re.match(r"^(#{1,6})\s", line)
        if heading:
            output.append(f"h{len(heading.group(1))}")
        elif line.startswith("- [ ]"):
            output.append("check")
        elif line.startswith("- "):
            output.append("li")
        elif re.fullmatch(r"\|.*\|", line):
            output.append("table")
        else:
            output.append("p")
    return output


def html_signature(rendered):
    return re.findall(r"<(/?[A-Za-z][\w-]*)\b", rendered)


def outline_projection(reader):
    output = []

    def visit(items):
        for item in items or []:
            if isinstance(item, list):
                visit(item)
                continue
            output.append(
                (
                    getattr(item, "title", str(item)),
                    reader.get_destination_page_number(item) + 1,
                )
            )

    visit(reader.outline)
    return output


def assert_pdf_text_within_media_box(reader):
    violations = []
    for page_number, page in enumerate(reader.pages, start=1):
        left = float(page.mediabox.left)
        right = float(page.mediabox.right)

        def visit(text, cm, tm, font, font_size):
            value = str(text or "").rstrip("\n")
            if not value:
                return
            font_name = str((font or {}).get("/BaseFont") or "/Helvetica")
            font_name = font_name.split("+")[-1].lstrip("/") or "Helvetica"
            try:
                width = stringWidth(value, font_name, font_size)
            except Exception:
                width = stringWidth(value, "Helvetica", font_size)
            origin = cm[4] + (tm[4] * cm[0]) + (tm[5] * cm[2])
            horizontal_scale = abs((tm[0] * cm[0]) + (tm[1] * cm[2])) or 1.0
            edge = origin + (width * horizontal_scale)
            if origin < left - 0.5 or edge > right + 0.5:
                violations.append((page_number, origin, edge, value))

        page.extract_text(visitor_text=visit)
    assert not violations, violations[:10]


def truth_projection(result):
    canonical = result["json"]
    assessment = canonical.get("assessment") or {}
    return {
        "identity": {
            key: value
            for key, value in (canonical.get("identity") or {}).items()
            if key not in {"report_language", "locale"}
        },
        "scores": (
            assessment.get("technical_score"),
            assessment.get("canonical_evidence_adjusted_score"),
            (assessment.get("maturity_signal") or {}).get("score"),
        ),
        "controls": [
            (
                item.get("id"),
                item.get("score"),
                item.get("presented_score"),
                item.get("status"),
                len(item.get("evidence") or []),
                len(item.get("findings") or []),
            )
            for item in assessment.get("sections") or []
        ],
        "stages": [
            (item.get("stage_id"), item.get("status"))
            for item in canonical.get("stage_summaries") or []
        ],
        "findings": [
            (item.get("finding_id"), item.get("priority"), item.get("location"))
            for item in canonical.get("canonical_findings") or []
        ],
        "artifact_types": [
            item.get("artifact_type")
            for item in (result.get("artifact_manifest") or {}).get("artifacts") or []
        ],
        "review": (
            result.get("human_review_required"),
            result.get("client_delivery_allowed"),
            result.get("report_finality"),
        ),
    }


def assert_exact_manifest(result):
    fields = {
        "findings_csv": "findings_csv",
        "evidence_csv": "evidence_csv",
        "candidate_register_json": "candidate_register_json",
        "remediation_backlog_json": "remediation_backlog_json",
        "markdown_report": "markdown",
        "html_report": "html",
        "canonical_json": "canonical_json",
    }
    entries = (result.get("artifact_manifest") or {}).get("artifacts") or []
    assert len(entries) == 8
    for entry in entries:
        artifact_type = entry["artifact_type"]
        if artifact_type == "comprehensive_pdf":
            retained = base64.b64decode(result["pdf_base64"])
        else:
            retained = result[fields[artifact_type]].encode("utf-8")
        assert hashlib.sha256(retained).hexdigest() == entry["sha256"]
        assert len(retained) == entry["size_bytes"]


def assert_structural_parity(english, spanish):
    en_result, en_reader, en_pages = english
    es_result, es_reader, es_pages = spanish
    assert len(es_pages) == len(en_pages)
    assert markdown_signature(es_result["markdown"]) == markdown_signature(en_result["markdown"])
    assert html_signature(es_result["html"]) == html_signature(en_result["html"])
    assert truth_projection(es_result) == truth_projection(en_result)

    en_outline = outline_projection(en_reader)
    es_outline = outline_projection(es_reader)
    assert [page for _, page in es_outline] == [page for _, page in en_outline]
    assert [title for title, _ in es_outline] == [
        SPANISH_OUTLINE[title] for title, _ in en_outline
    ]
    assert_pdf_text_within_media_box(es_reader)

    # Include every contents page before the first body bookmark.
    en_toc = "\n".join(en_pages[1:en_outline[1][1] - 1])
    es_toc = "\n".join(es_pages[1:es_outline[1][1] - 1])
    spanish_phase_titles = {
        SPANISH_OUTLINE[title] for title in PHASE_OUTLINE_TITLES
    }
    for title, page in en_outline[1:]:
        if title not in PHASE_OUTLINE_TITLES:
            assert f"{title}\n{page}" in en_toc
    for title, page in es_outline[1:]:
        if title not in spanish_phase_titles:
            assert f"{title}\n{page}" in es_toc
    for title in PHASE_OUTLINE_TITLES:
        assert title.casefold() in en_toc.casefold()
        assert SPANISH_OUTLINE[title].casefold() in es_toc.casefold()

    for index, (en_page, es_page) in enumerate(
        zip(en_reader.pages, es_reader.pages),
        start=1,
    ):
        assert list(en_page.mediabox) == list(es_page.mediabox)
        assert (en_page.rotation or 0) == (es_page.rotation or 0)
        assert en_pages[index - 1].count(
            f"Document page {index} of {len(en_pages)}"
        ) == 1
        assert es_pages[index - 1].count(
            f"Página del documento {index} de {len(es_pages)}"
        ) == 1
        assert len(" ".join(es_pages[index - 1].split())) >= 120


small_english_before = render(small_package("en"))
small_spanish = render(small_package("es-MX"))
small_english_after = render(small_package("en"))

rich_english = render(rich_input("en"))
rich_spanish = render(rich_input("es-MX"))
phase9_english = render_phase9(phase9_input("en"))
phase9_spanish = render_phase9(phase9_input("es-MX"))

# These are the exact pre-change hashes for the same synthetic fixtures. Removing
# the narrower fallback and the later evidence-bound Platform Parity wording
# must restore both formats byte-for-byte. Keep the historical hashes pinned.
prior_text_hashes = {'SMALL': {'markdown': '7a20754f1c9faeea70b4f87b2bd2ad40061ad3a402ec9065e05fc5e81fe06671', 'html': '29e98c518f48459a6bd0aedf30b951360db13ff44c2799d4e249d836522d7f45'}, 'RICH': {'html': '0ba5425ac385bc5307ded94bb6862179a538b92b093290e04316df684bf6ac65', 'markdown': '458f49d0206b1776605f233b022c43ccd5533b13fa35c853c75f94ac2dff0523'}, 'PHASE9': {'html': '8b88c58f2fc745e7f543321f100b56dd3b67e6d34db694fcde9cad3745498e0f', 'markdown': '053c24aea0e39a4925504e23aa129df8b5749c08f59381afa25af8f5077c6007'}}

new_fallback = "See individual scanner records for execution outcomes."
old_fallback = "No automated stage represented in this package has a retained terminal execution failure."
for name, english, spanish in (
    ("SMALL", small_english_before, small_spanish),
    ("RICH", rich_english, rich_spanish),
    ("PHASE9", phase9_english, phase9_spanish),
):
    for fmt in ("markdown", "html"):
        original = english[0][fmt]
        assert original.count(new_fallback) == 1, (name, fmt)
        assert old_fallback not in original, (name, fmt)
        restored = original.replace(new_fallback, old_fallback, 1)
        for updated, historical in (
            (
                "Status: Repository indicator review not established; runtime platform parity not assessed",
                "Status: Repository indicator review complete; runtime platform parity not assessed",
            ),
            (
                "Retain repository indicators tied to this revision before marking them assessed.",
                "Record repository indicators as assessed and leave runtime platform parity not assessed until device evidence is supplied.",
            ),
        ):
            assert restored.count(updated) == 1, (name, fmt)
            restored = restored.replace(updated, historical, 1)
        assert hashlib.sha256(restored.encode("utf-8")).hexdigest() == prior_text_hashes[name][fmt], (name, fmt)
    english_pdf = " ".join(" ".join(english[2]).split())
    spanish_pdf = " ".join(" ".join(spanish[2]).split())
    assert english_pdf.count(new_fallback) == 1, name
    assert old_fallback not in english_pdf, name
    assert spanish_pdf.count("Consulte los registros de cada analizador para conocer su resultado.") == 1, name

actual_goldens = {
    "small before": fingerprint(small_english_before[0]),
    "small after": fingerprint(small_english_after[0]),
    "rich": fingerprint(rich_english[0]),
    "phase 9": fingerprint(phase9_english[0]),
}
expected_goldens = {
    "small before": SMALL_ENGLISH_GOLDEN,
    "small after": SMALL_ENGLISH_GOLDEN,
    "rich": RICH_ENGLISH_GOLDEN,
    "phase 9": PHASE9_ENGLISH_GOLDEN,
}
if actual_goldens != expected_goldens:
    for name, actual in actual_goldens.items():
        if actual != expected_goldens[name]:
            print(f"Synthetic {name} fixture fingerprint: {actual!r}", flush=True)
# Raw Bandit output alone does not mean a finding was confirmed.
assert "confirmed material finding count=0; raw finding payload embedded=yes." in small_english_before[0]["markdown"]
assert small_english_before[0]["markdown"] == small_english_after[0]["markdown"]
assert small_english_before[0]["html"] == small_english_after[0]["html"]
assert small_english_before[0]["pdf_base64"] == small_english_after[0]["pdf_base64"]
assert "spanish_uses_english_canonical_section_contract" not in small_english_before[0]["premium_report_renderer"]
assert small_spanish[0]["premium_report_renderer"]["spanish_uses_english_canonical_section_contract"] is True
assert_structural_parity(small_english_before, small_spanish)
assert "bandit: consecutive exact-SHA passes 1/2; not established by this report." in "\n".join(small_english_before[2])
assert "bandit: pasadas consecutivas con SHA exacto 1/2; este informe no acredita el requisito." in "\n".join(small_spanish[2])

assert_structural_parity(rich_english, rich_spanish)
assert len(rich_english[2]) == len(rich_spanish[2]) == 47
assert len(outline_projection(rich_english[1])) == len(outline_projection(rich_spanish[1])) == 38
assert len(re.findall(r"(?m)^#{1,3}\s", rich_english[0]["markdown"])) == 88
assert len(re.findall(r"(?m)^#{1,3}\s", rich_spanish[0]["markdown"])) == 88

assert_structural_parity(phase9_english, phase9_spanish)
for finding_id in (
    "NICO-FINDING-E5CA1CA5C494",
    "NICO-FINDING-94D84D011F4D",
    "ARCH-1",
):
    assert finding_id in phase9_english[0]["markdown"]
    assert finding_id in phase9_spanish[0]["markdown"]
assert "componentes hij..." not in phase9_spanish[0]["markdown"]
assert len(phase9_english[2]) == len(phase9_spanish[2]) == 22
assert len(outline_projection(phase9_english[1])) == len(outline_projection(phase9_spanish[1])) == 20
assert len(re.findall(r"(?m)^#{1,3}\s", phase9_english[0]["markdown"])) == 79
assert len(re.findall(r"(?m)^#{1,3}\s", phase9_spanish[0]["markdown"])) == 79

for result in (small_spanish[0], rich_spanish[0], phase9_spanish[0]):
    assert_exact_manifest(result)
    assert "lang='es-MX'" in result["html"] or 'lang="es-MX"' in result["html"]
    visible_markdown = re.sub(r"<!--.*?-->", "", result["markdown"], flags=re.S)
    visible_html = html.unescape(
        re.sub(r"<!--.*?-->", "", result["html"], flags=re.S)
    )
    pdf_text = "\n".join(
        page.extract_text() or ""
        for page in PdfReader(
            io.BytesIO(base64.b64decode(result["pdf_base64"]))
        ).pages
    )
    for forbidden in (
        "Executive Decision Brief",
        "Priority Constraints and Decision Risks",
        "Canonical Technical Scorecard",
        "Architecture & Technical Debt",
        "Evidence Foundation",
        "Roadmap, Resourcing, and Decision",
        "NICO generated an automated",
        "Decision-oriented summary",
        "Exact immutable evidence item",
        "Review-limited finding",
        "One bounded evidence limitation",
        "Retained finding for",
        "Human context limitation for",
        "Substantive summary for",
        "Stakeholder interviews were not supplied",
        "No retained structured stage summary",
        "Human context or additional evidence",
        "The canonical finding was retained",
        "Evidence Evaluated",
        "Evidence Bound",
        "Evidence-Adjusted",
        "Unavailable or limited evidence",
        "AUTOMATED DRAFT",
        "Not scored",
        "Not supplied",
        "Requires human technical disposition",
        "Operations route complexity is reduced",
        "scanner execution(s) remain incomplete",
        "Exact-commit executable source signals were analyzed",
        "Historical workflow, job, and deployment outcomes are retained",
        "The delivery-capacity score is",
        "Commit, pull-request, merge, job, and deployment counts are retained",
        "STRONG",
        "## Registro detallado de hallazgos",
    ):
        assert forbidden not in visible_markdown
        assert forbidden not in visible_html
        assert forbidden not in pdf_text
    assert visible_markdown.count("Analizadores aplicables incompletos:") == 1
    assert visible_html.count("Analizadores aplicables incompletos:") == 1
    assert pdf_text.count("Analizadores aplicables incompletos:") == 1
    assert "Ã" not in pdf_text
    assert "\x00" not in pdf_text

# Each terminal format retains exactly one honest unavailable-contract explanation.
# Valid supplied deductions are separately exercised through the installed stack.
from nico.report_score_explanation import UNAVAILABLE, LABELS_ES
for triple, spanish_locale in (
    (small_english_before, False), (small_spanish, True),
    (rich_english, False), (rich_spanish, True),
    (phase9_english, False), (phase9_spanish, True),
):
    result, _, pages = triple
    explanation = LABELS_ES[UNAVAILABLE] if spanish_locale else UNAVAILABLE
    assert result["markdown"].count(explanation) == 1
    assert result["html"].count(explanation) == 1
    assert "\n".join(pages).count(explanation) == 1

small_result, _, small_pages = small_spanish
small_pdf_text = "\n".join(small_pages)
for token in (
    "BoneManTGRM/NICO",
    "7777777777777777777777777777777777777777",
    "comprun_premium",
    "ledger-premium",
    "apps/web/app/page.tsx:100",
    "RISK-P1-001",
    "bandit",
    "completed_with_findings",
    "WP-001",
):
    assert token in small_result["markdown"]
    assert token in small_result["html"]
    assert token in small_pdf_text

for heading in (
    "Resumen ejecutivo para decisiones",
    "Cuadro de puntuación técnica",
    "Fundamento de evidencia",
    "Hoja de ruta, recursos y decisión",
    "Registro compacto de hallazgos y remediación",
    "Puerta de revisión humana y aceptación",
):
    assert heading in small_result["markdown"]
    assert heading in small_result["html"]
    assert heading in small_pdf_text

assert "ENTREGA AL CLIENTE BLOQUEADA — ENTREGA AL CLIENTE NO AUTORIZADA" in small_result["markdown"]
assert "&lt;!-- CLIENT DELIVERY NOT AUTHORIZED --&gt;" not in small_result["html"]
assert small_result["markdown"].count("## Registro compacto de hallazgos y remediación") == 1
assert small_result["markdown"].count("## Índice completo de fuentes exactas") == 1
assert small_result["markdown"].count("## Puerta de revisión humana y aceptación") == 1

# Evidence-only opt-in for the designated synthetic workflow. These are the
# known three owned synthetic fixture constructors above, never inputs or logs.
import os
if os.environ.get("NICO_RETAIN_OWNED_PARITY_FIXTURES") == "1":
    import json
    from pathlib import Path

    fixtures = (
        ("small-en", small_english_before), ("small-es-MX", small_spanish),
        ("rich-en", rich_english), ("rich-es-MX", rich_spanish),
        ("phase9-en", phase9_english), ("phase9-es-MX", phase9_spanish),
    )
    # Only these six fixtures can be retained. The most recent separate
    # hosted rich es-MX proof was larger than 1 MiB; allow a finite margin.
    bytes_per_pdf = 3 * 1024 * 1024
    max_base64_length = 4 * ((bytes_per_pdf + 2) // 3)
    owned = {}
    rows = {}
    for name, item in fixtures:
        result, reader, _ = item
        assert result["human_review_required"] is True
        assert result["client_delivery_allowed"] is False
        assert result["approval_status"] == "pending_human_approval"
        assert result["delivery_status"] == "blocked_pending_human_approval"
        encoded = result["pdf_base64"]
        assert len(encoded) <= max_base64_length
        pdf = base64.b64decode(encoded, validate=True)
        assert 0 < len(pdf) <= bytes_per_pdf and pdf.startswith(b"%PDF-")
        digest = hashlib.sha256(pdf).hexdigest()
        assert digest == result["pdf_sha256"]
        owned[name] = pdf
        rows[name] = {
            "pdf_sha256": digest,
            "pdf_base64_sha256": hashlib.sha256(encoded.encode("ascii")).hexdigest(),
            "length_bytes": len(pdf),
            "base64_length": len(encoded),
            "page_count": len(reader.pages),
        }
    assert sum(map(len, owned.values())) <= 6 * bytes_per_pdf
    proof = Path("owned-parity-pdf-proof")
    proof.mkdir(mode=0o700, exist_ok=False)
    for name, pdf in owned.items():
        with (proof / (name + ".pdf")).open("xb") as output:
            output.write(pdf)
    with (proof / "receipt.json").open("x", encoding="utf-8") as output:
        json.dump({"schema": "nico.owned-parity-pdf-proof.v1", "fixtures": rows},
                  output, sort_keys=True, indent=2)

assert actual_goldens == expected_goldens, "One or more synthetic fixture artifact fingerprints changed"
'''

    # V87-Lnnnn is the one-based site in the unchanged embedded script.
    # Preserve DEVNULL on both streams. Never relay child text or traceback.
    import re
    import tempfile

    driver = r"""
import sys
from pathlib import Path

offset = int(sys.argv.pop())
destination = Path(sys.argv.pop())

fixtures = ("small before", "small after", "rich", "phase 9")
fields = ("markdown", "html", "pdf_base64", "pdf_sha256", "page_count")

def report(kind, _error, frame):
    site = 0
    scope = None
    while frame is not None:
        if frame.tb_frame.f_code.co_filename == "<string>" and frame.tb_lineno > offset:
            site = frame.tb_lineno - offset
            scope = frame.tb_frame.f_globals
        frame = frame.tb_next
    marker = f"V87-L{site:04d} {kind.__name__}"
    if site == 627 and kind is AssertionError and scope is not None:
        actual = scope.get("actual_goldens")
        expected = scope.get("expected_goldens")
        if (type(actual) is dict and type(expected) is dict
                and set(actual) == set(expected) == set(fixtures)
                and all(type(actual[k]) is dict and type(expected[k]) is dict
                        and set(actual[k]) == set(expected[k]) == set(fields) for k in fixtures)):
            mask = sum(1 << (i * len(fields) + j)
                       for i, k in enumerate(fixtures) for j, f in enumerate(fields)
                       if actual[k][f] != expected[k][f])
            if mask:
                marker += f" mask={mask:05x}"
    destination.write_text(marker, encoding="ascii")

sys.excepthook = report
"""
    with tempfile.TemporaryDirectory() as scratch:
        signal = Path(scratch) / "site"
        returncode = _quiet_report_worker(
            [sys.executable, "-c", driver + script, str(signal), str(driver.count("\n"))],
            cwd=repository_root,
            timeout=300,
            check=False,
        )
        diagnostic = "V87-L0000 WorkerError"
        if returncode != 0:
            try:
                with signal.open("rb") as stream:
                    token = stream.read(65)
            except OSError:
                token = b""
            masked = re.fullmatch(rb"V87-L0627 AssertionError mask=([0-9a-f]{5})", token)
            if masked is not None:
                mask = int(masked.group(1), 16)
                fixtures = ("small before", "small after", "rich", "phase 9")
                fields = ("markdown", "html", "pdf_base64", "pdf_sha256", "page_count")
                if mask:
                    labels = (f"{fixture}/{field}" for i, fixture in enumerate(fixtures)
                              for j, field in enumerate(fields) if mask & (1 << (5 * i + j)))
                    raise AssertionError("V87-L0627 differing components: " + ", ".join(labels)) from None
            if re.fullmatch(
                rb"V87-L[0-9]{4} (?:AssertionError|ValueError|TypeError|KeyError|"
                rb"IndexError|RuntimeError|AttributeError|ImportError|ModuleNotFoundError|"
                rb"FileNotFoundError|OSError|UnicodeError|PdfReadError|LayoutError|Exception)",
                token,
            ):
                diagnostic = token.decode("ascii")
            raise AssertionError(diagnostic) from None
