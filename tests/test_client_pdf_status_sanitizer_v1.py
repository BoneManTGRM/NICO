from __future__ import annotations

import io

from pypdf import PdfReader
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from nico.client_pdf_status_sanitizer_v1 import (
    _drop_internal_page,
    sanitize_client_pdf_status,
)


def _pdf(*pages: list[str]) -> bytes:
    output = io.BytesIO()
    document = canvas.Canvas(output, pagesize=letter, invariant=1)
    for lines in pages:
        y = 740
        for line in lines:
            document.drawString(45, y, line)
            y -= 16
        document.showPage()
    document.save()
    return output.getvalue()


def test_status_sanitizer_removes_internal_dump_pages_and_retains_client_pages() -> None:
    source = _pdf(
        [
            "NICO Comprehensive · comprun_test · FINAL",
            "FINAL REPORT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED",
            "FINAL REPORT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED",
            "Executive Decision Brief",
        ],
        [
            "Evidence Foundation",
            "Retained Evidence",
            "stage_execution.artifact_schema: internal.v1",
            "report_contract_reason: comprehensive_final_report_semantic_contract_failed",
            "human_evidence_summary.requires_human_review: True",
        ],
        [
            "Compact Finding and Remediation Register",
            "Complete Exact-Source Index",
            "nico/example.py:42",
        ],
        [
            "Human Review and Acceptance Gate",
            "AUTOMATED DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED",
        ],
    )

    sanitized = sanitize_client_pdf_status(source)
    reader = PdfReader(io.BytesIO(sanitized))
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert len(reader.pages) == 3
    assert "report_contract_reason" not in extracted
    assert "comprehensive_final_report_semantic_contract_failed" not in extracted
    assert "stage_execution.artifact_schema" not in extracted
    assert " · FINAL" not in extracted
    assert "FINAL REPORT" not in extracted
    assert extracted.count("AUTOMATED DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED") == 2
    assert "Complete Exact-Source Index" in extracted
    assert "Human Review and Acceptance Gate" in extracted


def test_status_sanitizer_rewrites_stale_authorized_cover_and_empty_copy() -> None:
    source = _pdf(
        [
            "NICO completed an authorized Comprehensive Technical Assessment for BoneManTGRM/NICO.",
            "The package combines repository health, exact-location findings, architecture evidence, a six-month roadmap, and actionable remediation guidance for engineering and executive review.",
            "No structured item was retained.",
        ]
    )

    sanitized = sanitize_client_pdf_status(source)
    extracted = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(sanitized)).pages
    )

    assert "completed an authorized" not in extracted
    assert "generated an automated Comprehensive Technical Assessment draft" in extracted
    assert "a roadmap framework" in extracted
    assert "No structured item was retained." not in extracted
    assert "No additional structured finding detail was retained" in extracted


def test_current_spanish_client_headings_prevent_internal_page_drop() -> None:
    for heading in (
        "Indice completo de fuentes exactas",
        "Resumen de evidencia del cliente",
        "Puerta de revision y aceptacion humana",
    ):
        assert _drop_internal_page(
            f"{heading}\nartifact_schema\nsnapshot."
        ) is False


def test_spanish_compact_decision_page_with_immutable_snapshot_is_retained() -> None:
    assert _drop_internal_page(
        "\n".join(
            (
                "Dependencias, seguridad y análisis estático · COMPLETO",
                "Evidencia conservada para la revisión humana.",
                "Conciliación y puntuación de evidencia · COMPLETO",
                "Instantánea inmutable del repositorio · COMPLETO",
            )
        )
    ) is False


def test_spanish_internal_immutable_snapshot_appendix_stage_is_dropped() -> None:
    assert _drop_internal_page(
        "\n".join(
            (
                "Instantánea inmutable del repositorio",
                "ID de etapa: immutable_repository_snapshot · Estado: COMPLETO",
                "Evidencia conservada",
            )
        )
    ) is True


def test_english_internal_immutable_snapshot_appendix_stage_is_dropped() -> None:
    assert _drop_internal_page(
        "\n".join(
            (
                "Immutable Repository Snapshot",
                "Stage ID: immutable_repository_snapshot · Status: COMPLETE",
                "Substantive summary for immutable repository snapshot.",
                "Immutable Repository Snapshot — Retained Evidence",
            )
        )
    ) is True


def test_english_executive_summary_survives_snapshot_prose_without_retaining_internal_paths() -> None:
    heading = "Executive Decision Brief"
    count = "7 client-review section(s) disclose unavailable or limited evidence."
    real_page = [
        heading,
        count,
        "No lockfile evidence was retained in the captured snapshot.",
        "No workflow files were present in the captured repository snapshot.",
    ]
    raw_name = "snapshot.tree_sha"
    raw_page = ["Evidence Foundation", "Retained Evidence", f"{raw_name}: internal metadata"]
    source = _pdf(["NICO Automated Draft"], real_page, raw_page)

    sanitized = sanitize_client_pdf_status(source)
    pages = [
        page.extract_text() or "" for page in PdfReader(io.BytesIO(sanitized)).pages
    ]

    assert len(pages) == 2
    assert heading in pages[1] and count in pages[1]
    assert "captured repository snapshot." in pages[1]
    assert all(raw_name not in page for page in pages)
