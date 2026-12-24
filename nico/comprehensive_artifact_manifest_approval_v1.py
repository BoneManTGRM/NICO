from __future__ import annotations

from nico.report_delivery_timing_v1 import report_delivery_phase_scope

from nico.report_pdf_text import extract_pdf_page_texts
from nico.report_delivery_timing_v1 import report_delivery_phase

import base64
import csv
import hashlib
import html
import io
import json
import re
from copy import deepcopy
from functools import wraps
from typing import Any, Iterable, Mapping

from pypdf import PdfReader, PdfWriter

VERSION = "nico.comprehensive-artifact-manifest-approval.v1"
MANIFEST_SCHEMA = "nico.comprehensive-artifact-manifest.v1"
APPROVAL_SCHEMA = "nico.comprehensive-exact-artifact-approval.v1"
# Legacy explicit-limit compatibility only; ordinary manifests have no page ceiling.
MAX_CLIENT_PDF_PAGES = 60

_FINALIZER_MARKER = "__nico_artifact_manifest_finalizer_v1__"
_GATE_MARKER = "__nico_artifact_manifest_gate_v1__"
_VALIDATION_MARKER = "__nico_artifact_manifest_validation_v1__"
_REQUEST_MARKER = "__nico_artifact_manifest_request_v1__"
_TRANSITION_MARKER = "__nico_artifact_manifest_transition_v1__"


def _text(value: Any, limit: int = 6000) -> str:
    normalized = " ".join(str(value or "").replace("\x7f", "-").split()).strip()
    return normalized if len(normalized) <= limit else normalized[: limit - 3].rstrip() + "..."


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _safe_filename(value: Any, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", _text(value, 300)).strip("-._")
    return cleaned or fallback


def _records(value: Any) -> list[dict[str, Any]]:
    return [deepcopy(dict(item)) for item in value or [] if isinstance(item, Mapping)]


def _csv_bytes(records: list[dict[str, Any]], fields: list[str]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for item in records:
        row: dict[str, Any] = {}
        for field in fields:
            value = item.get(field)
            if isinstance(value, (dict, list, tuple)):
                row[field] = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
            elif value is None:
                row[field] = ""
            else:
                row[field] = value
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8")


def _canonical_identity(canonical: Mapping[str, Any]) -> dict[str, str]:
    identity = canonical.get("identity") if isinstance(canonical.get("identity"), Mapping) else {}
    return {
        "repository": _text(identity.get("repository") or canonical.get("repository"), 400),
        "commit_sha": _text(identity.get("commit_sha") or canonical.get("commit_sha"), 120),
        "run_id": _text(identity.get("run_id") or canonical.get("run_id"), 180),
        "customer_id": _text(identity.get("customer_id") or canonical.get("customer_id"), 180),
        "project_id": _text(identity.get("project_id") or canonical.get("project_id"), 180),
        "evidence_ledger_id": _text(
            identity.get("evidence_ledger_id") or canonical.get("evidence_ledger_id"),
            180,
        ),
        "generation_timestamp": _text(
            identity.get("generated_at")
            or identity.get("generation_timestamp")
            or canonical.get("generated_at"),
            180,
        ),
        "report_language": _text(
            identity.get("report_language")
            or canonical.get("report_language")
            or "en",
            40,
        ),
    }


def _lifecycle() -> dict[str, Any]:
    return {
        "report_finality": "automated_draft",
        "automated_status": "complete",
        "client_review_package_status": "ready",
        "human_review_status": "pending",
        "client_delivery_status": "blocked",
        "review_package_ready": True,
        "human_approval_required": True,
        "client_delivery_allowed": False,
    }


def _pending_approval_record() -> dict[str, Any]:
    return {
        "artifact_schema": APPROVAL_SCHEMA,
        "reviewer_identity": None,
        "reviewer_role": None,
        "reviewer_authorized": False,
        "review_timestamp": None,
        "decision": "pending",
        "residual_risk_acceptance": None,
        "approved_pdf_sha256": None,
        "approved_json_sha256": None,
        "evidence_manifest_sha256": None,
        "approval_record_id": None,
        "reviewer_notes": None,
        "exact_artifact_approval_required": True,
        "client_delivery_allowed": False,
    }


def _reset_pending_authority(canonical: dict[str, Any]) -> None:
    """Reset every canonical authority projection before binding draft bytes."""

    canonical["lifecycle"] = _lifecycle()
    canonical["approval"] = _pending_approval_record()
    canonical["review_package_ready"] = True
    canonical["human_review_required"] = True
    canonical["human_review_completed"] = False
    canonical["client_delivery_allowed"] = False
    canonical["report_finality"] = "automated_draft"
    canonical["approval_status"] = "pending_human_approval"
    canonical["delivery_status"] = "blocked_pending_human_approval"

    assessment = (
        deepcopy(dict(canonical.get("assessment") or {}))
        if isinstance(canonical.get("assessment"), Mapping)
        else {}
    )
    assessment.update(
        {
            "human_review_required": True,
            "client_delivery_allowed": False,
            "report_finality": "automated_draft",
            "human_review_status": "pending_human_approval",
            "client_delivery_status": "blocked",
            "automated_status": "complete",
        }
    )
    for field in (
        "human_review_completed",
        "approval_status",
        "delivery_status",
        "review_package_ready",
    ):
        assessment.pop(field, None)
    canonical["assessment"] = assessment


def _candidate_register(canonical: Mapping[str, Any]) -> dict[str, Any]:
    assessment = canonical.get("assessment") if isinstance(canonical.get("assessment"), Mapping) else {}
    register = assessment.get("canonical_scanner_finding_register")
    if not isinstance(register, Mapping):
        register = canonical.get("canonical_scanner_finding_register")
    return deepcopy(dict(register)) if isinstance(register, Mapping) else {}


def _finding_register(canonical: Mapping[str, Any]) -> dict[str, Any]:
    register = canonical.get("client_finding_remediation_register")
    return deepcopy(dict(register)) if isinstance(register, Mapping) else {}


def _backlog(canonical: Mapping[str, Any]) -> dict[str, Any]:
    assessment = canonical.get("assessment") if isinstance(canonical.get("assessment"), Mapping) else {}
    return {
        "roadmap": deepcopy(canonical.get("roadmap") or assessment.get("roadmap") or []),
        "backlog": deepcopy(canonical.get("backlog") or assessment.get("backlog") or []),
        "work_packages": deepcopy(
            canonical.get("work_packages") or assessment.get("work_packages") or []
        ),
        "staffing_plan": deepcopy(
            canonical.get("staffing_plan") or assessment.get("staffing_plan") or []
        ),
        "approval_state": "illustrative_or_pending_stakeholder_validation",
    }


def _build_structured_exports(canonical: Mapping[str, Any]) -> dict[str, bytes]:
    findings_register = _finding_register(canonical)
    findings = _records(findings_register.get("code_findings")) + _records(
        findings_register.get("operational_findings")
    )
    candidate_register = _candidate_register(canonical)
    candidates = _records(candidate_register.get("findings"))
    finding_fields = [
        "finding_id",
        "priority",
        "priority_score",
        "priority_rationale",
        "technical_severity",
        "category",
        "finding_family",
        "title",
        "path",
        "line",
        "location",
        "observed_evidence",
        "business_impact",
        "recommended_correction",
        "verification",
        "verification_kind",
        "verification_outcome",
        "observed_verification_results",
        "disposition",
        "evidence_confidence",
        "critical_path_relevance",
    ]
    evidence_fields = [
        "candidate_id",
        "finding_id",
        "scanner",
        "category",
        "rule_id",
        "normalized_rule_family",
        "severity",
        "scanner_severity",
        "confidence",
        "reachability",
        "production_classification",
        "source_path",
        "line",
        "evidence",
        "evidence_quality",
        "evidence_digest_sha256",
        "duplicate_group_id",
        "batch_disposition_key",
        "proposed_disposition",
        "human_disposition",
        "disposition_rationale",
        "reviewer_identity",
        "review_timestamp",
        "raw_payload_retention_state",
    ]
    human = canonical.get("supplied_human_evidence")
    from nico.strategic_human_evidence_v1 import verify_strategic_human_evidence
    if verify_strategic_human_evidence(human):
        evidence_fields += ["record_type", "module_id", "canonical_pointer", "supplier_identity",
                            "observation_time", "source_reference", "evidence_status"]
        candidates = [{**item, "record_type": "scanner_candidate"} for item in candidates]
        for module_id in human.get("provided_module_ids") or []:
            module = human["modules"][module_id]
            candidates.append({
                "record_type": "supplied_human_evidence", "module_id": module_id,
                "canonical_pointer": f"/supplied_human_evidence/modules/{module_id}",
                "supplier_identity": module.get("reviewer", ""),
                "observation_time": module.get("observed_at", ""),
                "source_reference": module.get("source_reference", ""),
                "evidence_status": "excluded" if module.get("excluded") else "supplied_unverified",
                "evidence_digest_sha256": module["module_sha256"],
                "evidence": module.get("evidence", {}),
                "raw_payload_retention_state": "retained_in_canonical_json",
            })
    # Terminal exports must retain canonical truth separately from finding populations.
    truth_records = []
    for field in ("source_risk_observation_summary", "source_security_assurance", "authorization_evidence"):
        value = canonical.get(field)
        if isinstance(value, Mapping):
            truth_records.append((field, f"/{field}", value))
    for field, record_type in (("source_risk_observations", "source_risk_observation"),
                               ("requested_scanner_records", "scanner_applicability_execution")):
        for index, value in enumerate(canonical.get(field) or []):
            if isinstance(value, Mapping):
                truth_records.append((record_type, f"/{field}/{index}", value))
    assessment = canonical.get("assessment")
    if isinstance(assessment, Mapping) and isinstance(assessment.get("nico_release_provenance"), Mapping):
        truth_records.append(("release_provenance", "/assessment/nico_release_provenance",
                              assessment["nico_release_provenance"]))
    if truth_records:
        for field in ("record_type", "canonical_pointer", "evidence_status"):
            if field not in evidence_fields:
                evidence_fields.append(field)
        for item in candidates:
            item.setdefault("record_type", "scanner_candidate")
        for record_type, pointer, value in truth_records:
            candidates.append({"record_type": record_type, "canonical_pointer": pointer,
                "evidence": deepcopy(dict(value)), "evidence_status": "retained_canonical_evidence",
                "evidence_digest_sha256": _sha256(_json_bytes(value)),
                "raw_payload_retention_state": "retained_in_canonical_json"})
    return {
        "findings_csv": _csv_bytes(findings, finding_fields),
        "evidence_csv": _csv_bytes(candidates, evidence_fields),
        "candidate_register_json": _json_bytes(candidate_register),
        "remediation_backlog_json": _json_bytes(_backlog(canonical)),
    }


def _artifact_entry(
    *,
    artifact_type: str,
    filename: str,
    content: bytes | None,
    schema_version: str,
    identity: Mapping[str, str],
    digest_status: str = "retained",
) -> dict[str, Any]:
    return {
        "artifact_type": artifact_type,
        "filename": filename,
        "sha256": _sha256(content) if content is not None else None,
        "size_bytes": len(content) if content is not None else None,
        "schema_version": schema_version,
        "run_id": identity.get("run_id"),
        "commit_sha": identity.get("commit_sha"),
        "digest_status": digest_status,
    }


def _preliminary_entries(
    canonical: Mapping[str, Any],
    exports: Mapping[str, bytes],
) -> list[dict[str, Any]]:
    identity = _canonical_identity(canonical)
    run = _safe_filename(identity.get("run_id"), "run")
    return [
        _artifact_entry(
            artifact_type="findings_csv",
            filename=f"nico-{run}-findings.csv",
            content=exports["findings_csv"],
            schema_version=("nico.findings-csv.v2" if canonical.get("report_truth_schema") == "nico.report_truth.v2" else "nico.findings-csv.v1"),
            identity=identity,
        ),
        _artifact_entry(
            artifact_type="evidence_csv",
            filename=f"nico-{run}-evidence.csv",
            content=exports["evidence_csv"],
            schema_version=("nico.evidence-csv.v2" if canonical.get("supplied_human_evidence")
                            or b"canonical_pointer" in exports["evidence_csv"].splitlines()[0] else "nico.evidence-csv.v1"),
            identity=identity,
        ),
        _artifact_entry(
            artifact_type="candidate_register_json",
            filename=f"nico-{run}-candidate-register.json",
            content=exports["candidate_register_json"],
            schema_version="nico.canonical-scanner-findings.v1",
            identity=identity,
        ),
        _artifact_entry(
            artifact_type="remediation_backlog_json",
            filename=f"nico-{run}-remediation-backlog.json",
            content=exports["remediation_backlog_json"],
            schema_version="nico.remediation-backlog.v1",
            identity=identity,
        ),
    ]


def _render_manifest_approval_supplement(
    canonical: Mapping[str, Any],
    entries: list[dict[str, Any]],
) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    identity = _canonical_identity(canonical)
    lifecycle = canonical.get("lifecycle") if isinstance(canonical.get("lifecycle"), Mapping) else _lifecycle()
    approval = canonical.get("approval") if isinstance(canonical.get("approval"), Mapping) else _pending_approval_record()
    buffer = io.BytesIO()
    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "ManifestTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=23,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=9,
    )
    heading = ParagraphStyle(
        "ManifestHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        leading=14,
        textColor=colors.HexColor("#075985"),
        spaceBefore=6,
        spaceAfter=4,
    )
    body = ParagraphStyle(
        "ManifestBody",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=7.8,
        leading=10.1,
        textColor=colors.HexColor("#334155"),
        spaceAfter=4,
    )
    small = ParagraphStyle(
        "ManifestSmall",
        parent=body,
        fontSize=6.7,
        leading=8.3,
        textColor=colors.HexColor("#475569"),
        spaceAfter=2,
    )
    warning = ParagraphStyle(
        "ManifestWarning",
        parent=body,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor("#92400e"),
        backColor=colors.HexColor("#fef3c7"),
        borderColor=colors.HexColor("#f59e0b"),
        borderWidth=.7,
        borderPadding=7,
        spaceAfter=8,
    )

    def p(value: Any, style: ParagraphStyle = body, limit: int = 1800) -> Paragraph:
        return Paragraph(html.escape(_text(value, limit)), style)

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(.55 * inch, .35 * inch, "NICO | exact-artifact review package | automated draft")
        canvas.drawRightString(7.95 * inch, .35 * inch, f"Integrity {doc.page}")
        canvas.restoreState()

    identity_rows = [
        ["Repository", identity.get("repository") or "Not available"],
        ["Exact commit", identity.get("commit_sha") or "Not available"],
        ["Run ID", identity.get("run_id") or "Not available"],
        ["Evidence ledger ID", identity.get("evidence_ledger_id") or "Not available"],
        ["Generated", identity.get("generation_timestamp") or "Not available"],
    ]
    identity_table = Table(
        [[p(left, small), p(right, small)] for left, right in identity_rows],
        colWidths=[1.35 * inch, 6.05 * inch],
    )
    identity_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e0f2fe")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    artifact_rows = [["Artifact", "Filename", "SHA-256"]]
    for item in entries:
        artifact_rows.append(
            [
                item.get("artifact_type") or "",
                item.get("filename") or "",
                item.get("sha256")
                or "Digest unavailable — artifact integrity not established",
            ]
        )
    artifact_table = Table(
        [[p(cell, small, 900) for cell in row] for row in artifact_rows],
        colWidths=[1.35 * inch, 2.75 * inch, 3.3 * inch],
        repeatRows=1,
    )
    artifact_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0c4a6e")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story: list[Any] = [
        p("Client Artifact Manifest", title),
        p("AUTOMATED DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED", warning),
        identity_table,
        p("Retained structured artifacts", heading),
        artifact_table,
        Spacer(1, .08 * inch),
        p(
            "The SHA-256 values shown above bind retained artifacts whose final immutable bytes existed before this PDF was rendered. The final PDF and canonical JSON digests are recorded in the detached evidence manifest after rendering; the manifest's own digest is returned outside that manifest in the exact draft identity. A document cannot truthfully embed its own final byte digest without changing that digest.",
            body,
        ),
        PageBreak(),
        p("Human Review and Exact-Artifact Approval Record", title),
        p("REVIEW PACKAGE READY · HUMAN APPROVAL PENDING · CLIENT DELIVERY BLOCKED", warning),
        p("Lifecycle", heading),
        p(f"Review package ready: {'Yes' if lifecycle.get('review_package_ready') else 'No'}", body),
        p(f"Human approval: {_text(lifecycle.get('human_review_status') or 'pending').title()}", body),
        p(f"Client delivery: {_text(lifecycle.get('client_delivery_status') or 'blocked').title()}", body),
        p("Required approval record", heading),
    ]
    approval_rows = [
        ["Reviewer identity", approval.get("reviewer_identity") or "Pending"],
        ["Reviewer role", approval.get("reviewer_role") or "Pending"],
        ["Reviewer authorization", "Confirmed" if approval.get("reviewer_authorized") else "Pending"],
        ["Review timestamp", approval.get("review_timestamp") or "Pending"],
        ["Decision", approval.get("decision") or "Pending"],
        ["Residual-risk acceptance", approval.get("residual_risk_acceptance") or "Pending"],
        ["Approved PDF SHA-256", approval.get("approved_pdf_sha256") or "Recorded in detached approval receipt after decision"],
        ["Approved JSON SHA-256", approval.get("approved_json_sha256") or "Recorded in detached approval receipt after decision"],
        ["Evidence manifest SHA-256", approval.get("evidence_manifest_sha256") or "Recorded in detached approval receipt after decision"],
        ["Approval record ID", approval.get("approval_record_id") or "Pending"],
        ["Reviewer notes", approval.get("reviewer_notes") or "Pending"],
    ]
    approval_table = Table(
        [[p(left, small), p(right, small, 1000)] for left, right in approval_rows],
        colWidths=[1.65 * inch, 5.75 * inch],
    )
    approval_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e0f2fe")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.extend(
        [
            approval_table,
            p("Approval rule", heading),
            p(
                "Only an authorized human reviewer may approve the exact immutable PDF, canonical JSON, and detached evidence manifest digests. Any regeneration, score change, finding change, candidate disposition change, evidence change, or artifact replacement creates a new draft and invalidates prior approval.",
                body,
            ),
            p(
                "Automation cannot change this package to APPROVED FINAL or CLIENT DELIVERY AUTHORIZED.",
                warning,
            ),
        ]
    )
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=.55 * inch,
        rightMargin=.55 * inch,
        topMargin=.55 * inch,
        bottomMargin=.62 * inch,
        invariant=1,
        title="NICO Client Artifact Manifest and Approval Record",
        author="NICO",
    )
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def _append_pdf(base_pdf: bytes, supplement: bytes) -> bytes:
    writer = PdfWriter()
    for source in (base_pdf, supplement):
        for page in PdfReader(io.BytesIO(source)).pages:
            writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def _markdown_manifest(
    identity: Mapping[str, str],
    entries: list[dict[str, Any]],
    *,
    pdf_sha256: str,
    canonical_json_sha256: str,
    manifest_sha256: str,
) -> str:
    lines = [
        "## Client Artifact Manifest",
        "",
        "AUTOMATED DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED",
        "",
        f"- Repository: {identity.get('repository') or 'Not available'}",
        f"- Exact commit: {identity.get('commit_sha') or 'Not available'}",
        f"- Run ID: {identity.get('run_id') or 'Not available'}",
        f"- Evidence ledger ID: {identity.get('evidence_ledger_id') or 'Not available'}",
        "",
        "| Artifact | Filename | SHA-256 |",
        "|---|---|---|",
    ]
    for item in entries:
        lines.append(
            f"| {item.get('artifact_type')} | {item.get('filename')} | {item.get('sha256')} |"
        )
    lines.extend(
        [
            f"| comprehensive_pdf | nico-{_safe_filename(identity.get('run_id'), 'run')}-AUTOMATED-DRAFT-PENDING-APPROVAL.pdf | {pdf_sha256} |",
            f"| canonical_json | nico-{_safe_filename(identity.get('run_id'), 'run')}-canonical.json | {canonical_json_sha256} |",
            f"| evidence_manifest_json | nico-{_safe_filename(identity.get('run_id'), 'run')}-evidence-manifest.json | {manifest_sha256} |",
            "",
            "## Human Review and Exact-Artifact Approval Record",
            "",
            "- Review package ready: Yes",
            "- Human approval: Pending",
            "- Client delivery: Blocked",
            "- Reviewer identity: Pending",
            "- Reviewer role: Pending",
            "- Reviewer authorization: Pending",
            "- Decision: Pending",
            "- Approved PDF SHA-256: Pending exact-artifact approval",
            "- Approved JSON SHA-256: Pending exact-artifact approval",
            "- Evidence manifest SHA-256: Pending exact-artifact approval",
            "",
            "Only an authorized human reviewer may approve these exact digests. Any regenerated artifact returns to Automated Draft and blocks delivery.",
        ]
    )
    return "\n".join(lines).strip() + "\n"


def _preserve_outline_link_order(writer: PdfWriter) -> None:
    """Serialize sibling links before parent links, as in the sealed editions."""
    if "/Outlines" not in writer.root_object:
        return
    pending = [writer.root_object["/Outlines"]]
    seen = set()
    while pending:
        node = pending.pop()
        if id(node) in seen:
            raise ValueError("Repeated PDF outline node")
        seen.add(id(node))
        # pypdf 7 inserts /Parent before /Prev. Keep the original indirect
        # references and every other key in place on the new document only.
        keys = list(node)
        if "/Parent" in node and "/Prev" in node:
            i, j = keys.index("/Parent"), keys.index("/Prev")
            if i < j:
                keys[i], keys[j] = keys[j], keys[i]
                values = [(key, node.raw_get(key)) for key in keys]
                node.clear()
                node.update(values)
        for link in ("/Next", "/First"):
            if link in node:
                pending.append(node[link])


def _bind_pdf_catalog_language(pdf: bytes, locale: str) -> bytes:
    """Bind a supported canonical locale without rebuilding pages or navigation."""
    from pypdf.generic import NameObject, TextStringObject

    if locale not in ("en", "es-MX"):
        return pdf
    reader = PdfReader(io.BytesIO(pdf))
    existing = reader.trailer["/Root"].get("/Lang")
    if existing == locale:
        return pdf
    if existing is not None:
        raise ValueError("Final PDF language does not match the canonical report locale.")
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    writer.pdf_header = reader.pdf_header
    writer.root_object[NameObject("/Lang")] = TextStringObject(locale)
    _preserve_outline_link_order(writer)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def attach_artifact_manifest(package: Mapping[str, Any]) -> dict[str, Any]:
    output = deepcopy(dict(package))
    canonical = (
        deepcopy(dict(output.get("json") or {}))
        if isinstance(output.get("json"), Mapping)
        else {}
    )
    identity = _canonical_identity(canonical)
    _reset_pending_authority(canonical)

    exports = _build_structured_exports(canonical)
    entries = _preliminary_entries(canonical, exports)
    base_pdf = base64.b64decode(str(output.get("pdf_base64") or ""))
    if not base_pdf.startswith(b"%PDF"):
        raise ValueError("Artifact manifest requires a valid Comprehensive PDF.")
    # These retained artifacts already have immutable final bytes. Showing their
    # known digests does not create a self-reference: only the PDF, canonical JSON,
    # and detached manifest self-digest are produced after this supplement renders.
    supplement_entries = deepcopy(entries)
    supplement = _render_manifest_approval_supplement(canonical, supplement_entries)
    final_pdf = _bind_pdf_catalog_language(
        _append_pdf(base_pdf, supplement), identity["report_language"],
    )
    page_count = len(PdfReader(io.BytesIO(final_pdf)).pages)
    pdf_sha256 = _sha256(final_pdf)

    run = _safe_filename(identity.get("run_id"), "run")
    pdf_entry = _artifact_entry(
        artifact_type="comprehensive_pdf",
        filename=f"nico-{run}-AUTOMATED-DRAFT-PENDING-APPROVAL.pdf",
        content=final_pdf,
        schema_version="application/pdf",
        identity=identity,
    )
    canonical_truth_payload = deepcopy(canonical)
    canonical_truth_payload.pop("artifacts", None)
    canonical_truth_payload.pop("artifact_manifest", None)
    canonical_truth_payload_sha256 = _sha256(_json_bytes(canonical_truth_payload))
    canonical["artifacts"] = [
        *deepcopy(entries),
        deepcopy(pdf_entry),
        {
            "artifact_type": "canonical_json",
            "filename": f"nico-{run}-canonical.json",
            "sha256": canonical_truth_payload_sha256,
            "digest_scope": "canonical_truth_payload_excluding_artifact_self_reference",
            "schema_version": "nico.canonical-report-truth.v1",
            "run_id": identity.get("run_id"),
            "commit_sha": identity.get("commit_sha"),
            "digest_status": "payload_digest_retained; file_digest_in_detached_manifest",
        },
        {
            "artifact_type": "evidence_manifest_json",
            "filename": f"nico-{run}-evidence-manifest.json",
            "sha256": None,
            "digest_scope": "detached_self_digest_returned_outside_manifest",
            "schema_version": MANIFEST_SCHEMA,
            "run_id": identity.get("run_id"),
            "commit_sha": identity.get("commit_sha"),
            "digest_status": "detached_self_digest",
        },
    ]
    canonical["artifact_manifest"] = {
        "artifact_schema": MANIFEST_SCHEMA,
        "manifest_id": f"NICO-MANIFEST-{_sha256(_json_bytes({'identity': identity, 'pdf': pdf_sha256, 'entries': entries}))[:20].upper()}",
        "identity": identity,
        "artifact_count": len(canonical["artifacts"]),
        "artifacts": deepcopy(canonical["artifacts"]),
        "pdf_self_digest_bound_externally": True,
        "canonical_json_file_digest_bound_externally": True,
        "manifest_self_digest_bound_externally": True,
        "exact_artifact_approval_required": True,
        "digest_independent_manifest_supplement": True,
    }
    canonical_json = _json_bytes(canonical)
    canonical_json_sha256 = _sha256(canonical_json)

    manifest = {
        "artifact_schema": MANIFEST_SCHEMA,
        "manifest_id": canonical["artifact_manifest"]["manifest_id"],
        "identity": identity,
        "lifecycle": deepcopy(canonical["lifecycle"]),
        "artifacts": [
            *deepcopy(entries),
            deepcopy(pdf_entry),
            _artifact_entry(
                artifact_type="canonical_json",
                filename=f"nico-{run}-canonical.json",
                content=canonical_json,
                schema_version="nico.canonical-report-truth.v1",
                identity=identity,
            ),
        ],
        "approval": deepcopy(canonical["approval"]),
        "self_digest_location": "package.evidence_manifest_sha256",
        "rule": "Approval is valid only for the exact PDF, canonical JSON, and detached manifest digests retained with this run and commit.",
        "digest_independent_manifest_supplement": True,
    }
    manifest_json = _json_bytes(manifest)
    manifest_sha256 = _sha256(manifest_json)

    markdown = str(output.get("markdown") or "").rstrip()
    manifest_markdown = _markdown_manifest(
        identity,
        entries,
        pdf_sha256=pdf_sha256,
        canonical_json_sha256=canonical_json_sha256,
        manifest_sha256=manifest_sha256,
    )
    markdown = markdown + "\n\n" + manifest_markdown
    rendered_html = str(output.get("html") or "")
    html_section = (
        "<section data-nico-artifact-manifest=\"true\"><pre>"
        + html.escape(manifest_markdown)
        + "</pre></section>"
    )
    rendered_html = (
        rendered_html.replace("</body>", html_section + "</body>", 1)
        if "</body>" in rendered_html
        else rendered_html + html_section
    )

    draft_identity = {
        "artifact_schema": "nico.comprehensive-draft-artifact-identity.v1",
        "repository": identity.get("repository"),
        "commit_sha": identity.get("commit_sha"),
        "run_id": identity.get("run_id"),
        "evidence_ledger_id": identity.get("evidence_ledger_id"),
        "pdf_sha256": pdf_sha256,
        "canonical_json_sha256": canonical_json_sha256,
        "evidence_manifest_sha256": manifest_sha256,
        "manifest_id": manifest["manifest_id"],
        "report_finality": "automated_draft",
        "human_review_status": "pending",
        "client_delivery_status": "blocked",
    }
    output.update(
        {
            "json": canonical,
            "canonical_json": canonical_json.decode("utf-8"),
            "canonical_json_sha256": canonical_json_sha256,
            "findings_csv": exports["findings_csv"].decode("utf-8"),
            "findings_csv_sha256": _sha256(exports["findings_csv"]),
            "evidence_csv": exports["evidence_csv"].decode("utf-8"),
            "evidence_csv_sha256": _sha256(exports["evidence_csv"]),
            "candidate_register_json": exports["candidate_register_json"].decode("utf-8"),
            "candidate_register_sha256": _sha256(exports["candidate_register_json"]),
            "remediation_backlog_json": exports["remediation_backlog_json"].decode("utf-8"),
            "remediation_backlog_sha256": _sha256(exports["remediation_backlog_json"]),
            "artifact_manifest": manifest,
            "evidence_manifest_json": manifest_json.decode("utf-8"),
            "evidence_manifest_sha256": manifest_sha256,
            "draft_artifact_identity": draft_identity,
            "pdf_base64": base64.b64encode(final_pdf).decode("ascii"),
            "pdf_sha256": pdf_sha256,
            "pdf_page_count": page_count,
            "core_report_page_count": page_count,
            "final_package_page_count": page_count,
            "markdown": markdown,
            "markdown_sha256": _sha256(markdown.encode("utf-8")),
            "html": rendered_html,
            "html_sha256": _sha256(rendered_html.encode("utf-8")),
            "review_package_ready": True,
            "human_review_status": "pending",
            "client_delivery_status": "blocked",
            "report_finality": "automated_draft",
            "approval_status": "pending_human_approval",
            "delivery_status": "blocked_pending_human_approval",
            "human_review_required": True,
            "client_delivery_allowed": False,
            "digest_independent_manifest_supplement": True,
        }
    )
    completion = deepcopy(dict(output.get("client_report_completion") or {}))
    completion.update(
        {
            "artifact_manifest_version": VERSION,
            "artifact_manifest_present": True,
            "detached_manifest_binds_final_pdf": True,
            "detached_manifest_binds_canonical_json": True,
            "exact_artifact_approval_record_present": True,
            "review_package_ready": True,
            "human_review_status": "pending",
            "client_delivery_status": "blocked",
            "page_count": page_count,
            "client_pdf_page_count": page_count,
            "digest_independent_manifest_supplement": True,
        }
    )
    output["client_report_completion"] = completion
    return output


def _flowing_manifest_block(texts: list[str]) -> tuple[int, int] | None:
    """Identify only the renderer-owned, consecutively numbered supplement."""
    footers = (
        "NICO | exact-artifact review package | automated draft",
        "NICO | paquete de revisión de artefactos exactos | borrador automatizado",
    )
    normalized = [" ".join(text.split()) for text in texts]
    owned = [i for i, text in enumerate(normalized) if any(f in text for f in footers)]
    if not owned:
        return None  # Older supplements retain the strict legacy refresh path.
    start, end = owned[0], owned[-1] + 1
    if owned != list(range(start, end)):
        raise ValueError("Pending PDF manifest ownership is not contiguous; regenerate this draft first.")
    for ordinal, index in enumerate(owned, 1):
        labels = re.findall(r"(?:Integrity(?: sheet)?|Integridad(?: hoja)?) (\d+)(?!\d)", normalized[index])
        if labels != [str(ordinal)]:
            raise ValueError("Pending PDF manifest ownership labels are invalid; regenerate this draft first.")
    titles = ("Client Artifact Manifest", "Manifiesto de artefactos del cliente")
    approvals = ("Human Review and Exact-Artifact Approval Record",
                 "Registro de revisión humana y aprobación de artefactos exactos")
    title_pages = [i for i in owned if any(t in normalized[i] for t in titles)]
    approval_pages = [i for i in owned if any(t in normalized[i] for t in approvals)]
    if title_pages != [start] or len(approval_pages) != 1 or approval_pages[0] <= start:
        raise ValueError("Pending PDF manifest supplement boundary is invalid; regenerate this draft first.")
    table_text = " ".join(normalized[start:approval_pages[0]])
    if "SHA-256" not in table_text or not any(title in table_text for title in (
        "Retained structured artifacts", "Artefactos estructurados preservados",
        "Artefactos estructurados conservados",
    )):
        raise ValueError("Pending PDF manifest artifact table is missing; regenerate this draft first.")
    if not any(marker in normalized[end - 1] for marker in (
        "Automation cannot change this package to APPROVED FINAL or CLIENT DELIVERY AUTHORIZED.",
        "La automatización no puede cambiar este paquete a FINAL APROBADO ni AUTORIZAR LA ENTREGA AL CLIENTE.",
    )):
        raise ValueError("Pending PDF manifest approval tail is missing; regenerate this draft first.")
    return start, end


@report_delivery_phase("manifest_refresh")
def _refresh_visible_manifest(pdf: bytes, canonical: Mapping[str, Any], entries: list[dict[str, Any]]) -> bytes:
    """Replace the owned manifest supplement before binding a changed draft.

    The supplement is independent of its own PDF/JSON digests, but its table
    contains Markdown/HTML/CSV digests and must follow changes to those bytes.
    Preserve page objects when pagination is unchanged; rebuild navigation when
    a proven flowing supplement changes size. Ambiguous ownership fails closed.
    """
    from pypdf.generic import NameObject
    from nico.comprehensive_manifest_navigation_v1 import _page_overlay, _rewrite_local_page_labels

    reader = PdfReader(io.BytesIO(pdf))
    texts = list(extract_pdf_page_texts(pdf))
    if len(texts) != len(reader.pages):
        raise ValueError("manifest PDF text population mismatch")
    block = _flowing_manifest_block(texts)
    if block is not None:
        start, end = block
        compact = "".join("".join(text.split()) for text in texts[start:end])
        if all(item.get("sha256") and item["sha256"] in compact for item in entries):
            return pdf
        replacement_bytes = _render_manifest_approval_supplement(canonical, entries)
        replacement = PdfReader(io.BytesIO(replacement_bytes))
        replacement_texts = list(extract_pdf_page_texts(replacement_bytes))
        if _flowing_manifest_block(replacement_texts) != (0, len(replacement.pages)):
            raise ValueError("Replacement manifest ownership cannot be established.")
        if any(list(page.mediabox) != list(reader.pages[start].mediabox)
               for page in replacement.pages):
            raise ValueError("Pending PDF manifest page dimensions changed; regenerate this draft first.")
        writer = PdfWriter()
        if end - start == len(replacement.pages):
            # Preserve every page object and bookmark destination when pagination
            # is unchanged, including all approval continuation pages.
            writer.clone_document_from_reader(reader)
            writer.pdf_header = reader.pdf_header
            for offset, source in enumerate(replacement.pages):
                target = writer.pages[start + offset]
                if list(target.mediabox) != list(source.mediabox):
                    raise ValueError("Pending PDF manifest page dimensions changed; regenerate this draft first.")
                target[NameObject("/Resources")] = source["/Resources"].clone(writer)
                target.replace_contents(source.get_contents().clone(writer))
                _rewrite_local_page_labels(target, writer)
                from nico.comprehensive_semantic_navigation_v1 import _page_overlay as localized_page_overlay
                spanish = _canonical_identity(canonical)["report_language"].casefold().startswith("es")
                overlay = PdfReader(io.BytesIO(localized_page_overlay(
                    start + offset + 1, len(reader.pages), spanish=spanish,
                )))
                target.merge_page(overlay.pages[0])
            output = io.BytesIO()
            writer.write(output)
            return output.getvalue()
        # Only the proven owned block is replaced. Rebuild contents, bookmarks
        # and physical labels against the resulting actual page population.
        from nico.comprehensive_semantic_navigation_v1 import semantic_renumber_and_outline
        for page in [*reader.pages[:start], *replacement.pages, *reader.pages[end:]]:
            writer.add_page(page)
        output = io.BytesIO()
        writer.write(output)
        return semantic_renumber_and_outline(output.getvalue(), owned_toc_only=True)
    manifest_titles = ("Client Artifact Manifest", "Manifiesto de artefactos del cliente")
    table_titles = ("Retained structured artifacts", "Artefactos estructurados preservados",
                    "Artefactos estructurados conservados")
    approval_titles = ("Human Review and Exact-Artifact Approval Record",
                       "Registro de revisión humana y aprobación de artefactos exactos")
    normalized = [" ".join(text.split()) for text in texts]
    candidates = [i for i, text in enumerate(normalized)
                  if any(title in text for title in manifest_titles)
                  and any(title in text for title in table_titles)
                  and "SHA-256" in text]
    if len(candidates) != 1:
        raise ValueError("Pending PDF manifest page cannot be identified uniquely; regenerate this draft first.")
    index = candidates[0]
    if index + 1 >= len(texts) or not any(title in normalized[index + 1] for title in approval_titles):
        raise ValueError("Pending PDF manifest supplement boundary is invalid; regenerate this draft first.")
    compact = "".join(texts[index].split())
    if all(item.get("sha256") and item["sha256"] in compact for item in entries):
        return pdf
    supplement = PdfReader(io.BytesIO(_render_manifest_approval_supplement(canonical, entries)))
    if len(supplement.pages) != 2:
        raise ValueError("Pending PDF manifest pagination changed; regenerate this draft first.")
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    writer.pdf_header = reader.pdf_header
    target = writer.pages[index]
    replacement = supplement.pages[0]
    if list(target.mediabox) != list(replacement.mediabox):
        raise ValueError("Pending PDF manifest page dimensions changed; regenerate this draft first.")
    target[NameObject("/Resources")] = replacement["/Resources"].clone(writer)
    # Update the writer-owned content object as well as the page reference;
    # assigning /Contents directly can discard the subsequently merged footer.
    target.replace_contents(replacement.get_contents().clone(writer))
    page_label = PdfReader(io.BytesIO(_page_overlay(index + 1, len(reader.pages))))
    target.merge_page(page_label.pages[0])
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def rebind_artifact_manifest(package: Mapping[str, Any]) -> dict[str, Any]:
    """Recompute a pending draft manifest after a pre-approval artifact update.

    Refresh the owned visible supplement, preserving report body pages and
    rebuilding navigation when its evidence-sized pagination changes. Then bind
    all final bytes and reset the exact artifact lifecycle to pending. Approved
    editions are never changed here.
    """

    output = deepcopy(dict(package))
    existing_manifest = output.get("artifact_manifest")
    if not isinstance(existing_manifest, Mapping):
        raise ValueError("Artifact manifest rebinding requires an existing detached manifest.")
    existing_identity = output.get("draft_artifact_identity")
    if (
        _text(existing_manifest.get("artifact_schema")) != MANIFEST_SCHEMA
        or not _text(existing_manifest.get("manifest_id"))
        or not isinstance(existing_identity, Mapping)
        or _text(existing_identity.get("artifact_schema"))
        != "nico.comprehensive-draft-artifact-identity.v1"
        or any(
            not _text(existing_identity.get(field))
            for field in (
                "pdf_sha256",
                "canonical_json_sha256",
                "evidence_manifest_sha256",
                "manifest_id",
            )
        )
    ):
        raise ValueError("Artifact manifest rebinding requires a complete exact draft identity.")
    lifecycle = output.get("json")
    lifecycle = lifecycle.get("lifecycle") if isinstance(lifecycle, Mapping) else {}
    lifecycle = lifecycle if isinstance(lifecycle, Mapping) else {}
    if (
        output.get("client_delivery_allowed") is True
        or isinstance(output.get("accepted_edition"), Mapping)
        or _text(output.get("human_review_status")).casefold() == "approved"
        or _text(output.get("approval_status")).casefold() in {"approved", "approved_final"}
        or _text(lifecycle.get("human_review_status")).casefold() == "approved"
        or lifecycle.get("client_delivery_allowed") is True
    ):
        raise ValueError("Approved or delivery-authorized artifacts cannot be rebound in place.")
    completion = output.get("client_report_completion")
    completion = completion if isinstance(completion, Mapping) else {}
    embedded_manifest = output.get("json")
    embedded_manifest = (
        embedded_manifest.get("artifact_manifest")
        if isinstance(embedded_manifest, Mapping)
        else {}
    )
    embedded_manifest = embedded_manifest if isinstance(embedded_manifest, Mapping) else {}
    if not all(
        marker is True
        for marker in (
            output.get("digest_independent_manifest_supplement"),
            completion.get("digest_independent_manifest_supplement"),
            existing_manifest.get("digest_independent_manifest_supplement"),
            embedded_manifest.get("digest_independent_manifest_supplement"),
        )
    ):
        raise ValueError(
            "Artifact manifest rebinding requires a digest-independent manifest supplement; regenerate this draft first."
        )
    canonical = (
        deepcopy(dict(output.get("json") or {}))
        if isinstance(output.get("json"), Mapping)
        else {}
    )
    identity = _canonical_identity(canonical)
    _reset_pending_authority(canonical)

    markdown = str(output.get("markdown") or "")
    rendered_html = str(output.get("html") or "")
    if not markdown or not rendered_html:
        raise ValueError("Artifact manifest rebinding requires retained Markdown and HTML.")
    try:
        pdf = base64.b64decode(str(output.get("pdf_base64") or ""), validate=True)
        page_count = len(PdfReader(io.BytesIO(pdf)).pages)
    except Exception as exc:
        raise ValueError("Artifact manifest rebinding requires a valid Comprehensive PDF.") from exc
    if not pdf.startswith(b"%PDF") or page_count < 1:
        raise ValueError("Artifact manifest rebinding requires a valid Comprehensive PDF.")

    from nico import comprehensive_manifest_navigation_v1 as navigation

    run = _safe_filename(identity.get("run_id"), "run")
    retained = {
        "findings_csv": str(output.get("findings_csv") or "").encode("utf-8"),
        "evidence_csv": str(output.get("evidence_csv") or "").encode("utf-8"),
        "candidate_register_json": str(
            output.get("candidate_register_json") or ""
        ).encode("utf-8"),
        "remediation_backlog_json": str(
            output.get("remediation_backlog_json") or ""
        ).encode("utf-8"),
    }
    missing_retained = sorted(name for name, content in retained.items() if not content)
    if missing_retained:
        raise ValueError(
            "Artifact manifest rebinding omitted retained structured artifacts: "
            + ", ".join(missing_retained)
        )
    token = navigation._CONTEXT.set(deepcopy(output))
    try:
        entries = [
            _artifact_entry(
                artifact_type="findings_csv",
                filename=f"nico-{run}-findings.csv",
                content=retained["findings_csv"],
                schema_version=("nico.findings-csv.v2" if canonical.get("report_truth_schema") == "nico.report_truth.v2" else "nico.findings-csv.v1"),
                identity=identity,
            ),
            _artifact_entry(
                artifact_type="evidence_csv",
                filename=f"nico-{run}-evidence.csv",
                content=retained["evidence_csv"],
                schema_version="nico.evidence-csv.v1",
                identity=identity,
            ),
            _artifact_entry(
                artifact_type="candidate_register_json",
                filename=f"nico-{run}-candidate-register.json",
                content=retained["candidate_register_json"],
                schema_version="nico.canonical-scanner-findings.v1",
                identity=identity,
            ),
            _artifact_entry(
                artifact_type="remediation_backlog_json",
                filename=f"nico-{run}-remediation-backlog.json",
                content=retained["remediation_backlog_json"],
                schema_version="nico.remediation-backlog.v1",
                identity=identity,
            ),
            _artifact_entry(
                artifact_type="markdown_report",
                filename=f"nico-{run}.md",
                content=markdown.encode("utf-8"),
                schema_version="text/markdown",
                identity=identity,
            ),
            _artifact_entry(
                artifact_type="html_report",
                filename=f"nico-{run}.html",
                content=rendered_html.encode("utf-8"),
                schema_version="text/html",
                identity=identity,
            ),
        ]
        pdf = _bind_pdf_catalog_language(
            _refresh_visible_manifest(pdf, canonical, entries), identity["report_language"],
        )
        page_count = len(PdfReader(io.BytesIO(pdf)).pages)
        pdf_entry = _artifact_entry(
            artifact_type="comprehensive_pdf",
            filename=f"nico-{run}-AUTOMATED-DRAFT-PENDING-APPROVAL.pdf",
            content=pdf,
            schema_version="application/pdf",
            identity=identity,
        )
    finally:
        navigation._CONTEXT.reset(token)

    pdf_sha256 = _sha256(pdf)
    canonical_truth_payload = deepcopy(canonical)
    canonical_truth_payload.pop("artifacts", None)
    canonical_truth_payload.pop("artifact_manifest", None)
    canonical_truth_payload_sha256 = _sha256(_json_bytes(canonical_truth_payload))
    canonical["artifacts"] = [
        *deepcopy(entries),
        deepcopy(pdf_entry),
        {
            "artifact_type": "canonical_json",
            "filename": f"nico-{run}-canonical.json",
            "sha256": canonical_truth_payload_sha256,
            "digest_scope": "canonical_truth_payload_excluding_artifact_self_reference",
            "schema_version": "nico.canonical-report-truth.v1",
            "run_id": identity.get("run_id"),
            "commit_sha": identity.get("commit_sha"),
            "digest_status": "payload_digest_retained; file_digest_in_detached_manifest",
        },
        {
            "artifact_type": "evidence_manifest_json",
            "filename": f"nico-{run}-evidence-manifest.json",
            "sha256": None,
            "digest_scope": "detached_self_digest_returned_outside_manifest",
            "schema_version": MANIFEST_SCHEMA,
            "run_id": identity.get("run_id"),
            "commit_sha": identity.get("commit_sha"),
            "digest_status": "detached_self_digest",
        },
    ]
    manifest_id = (
        f"NICO-MANIFEST-{_sha256(_json_bytes({'identity': identity, 'pdf': pdf_sha256, 'entries': entries}))[:20].upper()}"
    )
    canonical["artifact_manifest"] = {
        "artifact_schema": MANIFEST_SCHEMA,
        "manifest_id": manifest_id,
        "identity": identity,
        "artifact_count": len(canonical["artifacts"]),
        "artifacts": deepcopy(canonical["artifacts"]),
        "pdf_self_digest_bound_externally": True,
        "canonical_json_file_digest_bound_externally": True,
        "manifest_self_digest_bound_externally": True,
        "exact_artifact_approval_required": True,
        "digest_independent_manifest_supplement": True,
    }
    canonical_json = _json_bytes(canonical)
    canonical_json_sha256 = _sha256(canonical_json)
    token = navigation._CONTEXT.set(deepcopy(output))
    try:
        canonical_entry = _artifact_entry(
            artifact_type="canonical_json",
            filename=f"nico-{run}-canonical.json",
            content=canonical_json,
            schema_version="nico.canonical-report-truth.v1",
            identity=identity,
        )
    finally:
        navigation._CONTEXT.reset(token)
    manifest = {
        "artifact_schema": MANIFEST_SCHEMA,
        "manifest_id": manifest_id,
        "identity": identity,
        "lifecycle": deepcopy(canonical["lifecycle"]),
        "artifacts": [*deepcopy(entries), deepcopy(pdf_entry), canonical_entry],
        "approval": deepcopy(canonical["approval"]),
        "self_digest_location": "package.evidence_manifest_sha256",
        "rule": "Approval is valid only for the exact PDF, canonical JSON, and detached manifest digests retained with this run and commit.",
        "digest_independent_manifest_supplement": True,
    }
    manifest_json = _json_bytes(manifest)
    manifest_sha256 = _sha256(manifest_json)
    draft_identity = {
        "artifact_schema": "nico.comprehensive-draft-artifact-identity.v1",
        "repository": identity.get("repository"),
        "commit_sha": identity.get("commit_sha"),
        "run_id": identity.get("run_id"),
        "evidence_ledger_id": identity.get("evidence_ledger_id"),
        "pdf_sha256": pdf_sha256,
        "canonical_json_sha256": canonical_json_sha256,
        "evidence_manifest_sha256": manifest_sha256,
        "manifest_id": manifest_id,
        "report_finality": "automated_draft",
        "human_review_status": "pending",
        "client_delivery_status": "blocked",
    }
    output.update(
        {
            "json": canonical,
            "canonical_json": canonical_json.decode("utf-8"),
            "canonical_json_sha256": canonical_json_sha256,
            "json_sha256": canonical_json_sha256,
            "canonical_truth_sha256": canonical_json_sha256,
            "findings_csv_sha256": _sha256(retained["findings_csv"]),
            "evidence_csv_sha256": _sha256(retained["evidence_csv"]),
            "candidate_register_sha256": _sha256(retained["candidate_register_json"]),
            "remediation_backlog_sha256": _sha256(retained["remediation_backlog_json"]),
            "artifact_manifest": manifest,
            "evidence_manifest_json": manifest_json.decode("utf-8"),
            "evidence_manifest_sha256": manifest_sha256,
            "draft_artifact_identity": draft_identity,
            "pdf_base64": base64.b64encode(pdf).decode("ascii"),
            "pdf_sha256": pdf_sha256,
            "pdf_size_bytes": len(pdf),
            "pdf_page_count": page_count,
            "final_package_page_count": page_count,
            "markdown_sha256": _sha256(markdown.encode("utf-8")),
            "html_sha256": _sha256(rendered_html.encode("utf-8")),
            "review_package_ready": True,
            "human_review_status": "pending",
            "client_delivery_status": "blocked",
            "report_finality": "automated_draft",
            "approval_status": "pending_human_approval",
            "delivery_status": "blocked_pending_human_approval",
            "human_review_required": True,
            "client_delivery_allowed": False,
            "digest_independent_manifest_supplement": True,
        }
    )
    updated_completion = deepcopy(dict(output.get("client_report_completion") or {}))
    updated_completion.update(
        {
            "artifact_manifest_present": True,
            "detached_manifest_binds_final_pdf": True,
            "detached_manifest_binds_canonical_json": True,
            "exact_artifact_approval_record_present": True,
            "review_package_ready": True,
            "human_review_status": "pending",
            "client_delivery_status": "blocked",
            "page_count": page_count,
            "client_pdf_page_count": page_count,
            "digest_independent_manifest_supplement": True,
        }
    )
    output["client_report_completion"] = updated_completion
    content_integrity = deepcopy(dict(output.get("content_integrity") or {}))
    content_integrity.update(
        {
            "markdown_sha256": output["markdown_sha256"],
            "html_sha256": output["html_sha256"],
            "pdf_sha256": output["pdf_sha256"],
            "json_sha256": canonical_json_sha256,
            "canonical_json_sha256": canonical_json_sha256,
            "evidence_manifest_sha256": manifest_sha256,
        }
    )
    output["content_integrity"] = content_integrity
    return output


def _patch_final_review_gate() -> None:
    from nico import client_final_review_gate_patch as gate

    current = gate.build_client_final_review_gate
    if getattr(current, _GATE_MARKER, False):
        return

    @wraps(current)
    def build_client_final_review_gate(result: dict[str, Any]) -> dict[str, Any]:
        output = deepcopy(current(result))
        manifest = result.get("artifact_manifest")
        identity = result.get("draft_artifact_identity")
        checks = list(output.get("checklist") or [])
        manifest_present = isinstance(manifest, Mapping) and bool(manifest.get("manifest_id"))
        identity_present = isinstance(identity, Mapping) and all(
            _text(identity.get(key))
            for key in ("pdf_sha256", "canonical_json_sha256", "evidence_manifest_sha256")
        )
        checks.extend(
            [
                {
                    "id": "detached_artifact_manifest_present",
                    "passed": manifest_present,
                    "label": "Detached exact-artifact manifest is present.",
                },
                {
                    "id": "draft_artifact_identity_complete",
                    "passed": identity_present,
                    "label": "Draft PDF, canonical JSON, and manifest digests are retained.",
                },
            ]
        )
        blockers = [item["label"] for item in checks if not item.get("passed")]
        output.update(
            {
                "artifact_schema": "nico.client_final_review_gate.v2",
                "status": (
                    "ready_for_final_human_review_with_disclosures"
                    if not blockers
                    else "blocked_missing_final_review_evidence"
                ),
                "report_finality": "automated_draft",
                "automation_finality": "automated_draft_pending_human_approval",
                "review_package_ready": not blockers,
                "approval_status": "pending_human_approval",
                "delivery_status": "blocked_pending_human_approval",
                "client_delivery_allowed": False,
                "checklist": checks,
                "blockers": blockers,
                "draft_artifact_identity": deepcopy(identity) if isinstance(identity, Mapping) else {},
                "artifact_manifest_id": manifest.get("manifest_id") if isinstance(manifest, Mapping) else "",
                "rule": "Client delivery remains blocked until authorized human reviewers approve the exact PDF, canonical JSON, and detached manifest digests.",
            }
        )
        return output

    setattr(build_client_final_review_gate, _GATE_MARKER, True)
    setattr(build_client_final_review_gate, "_nico_previous", current)
    gate.build_client_final_review_gate = build_client_final_review_gate


def _patch_final_review_workflow() -> None:
    from nico import final_review_workflow as workflow

    current_validation = workflow.final_review_validation
    if not getattr(current_validation, _VALIDATION_MARKER, False):

        @wraps(current_validation)
        def final_review_validation(approval: dict[str, Any]) -> dict[str, Any]:
            output = deepcopy(current_validation(approval))
            report = workflow._report_for_run(
                str(approval.get("report_id") or approval.get("run_id") or "")
            )
            formats = report.get("formats") if isinstance(report.get("formats"), Mapping) else {}
            canonical = formats.get("json") if isinstance(formats.get("json"), Mapping) else {}
            identity = (
                canonical.get("draft_artifact_identity")
                if isinstance(canonical.get("draft_artifact_identity"), Mapping)
                else report.get("draft_artifact_identity")
            )
            manifest = (
                canonical.get("artifact_manifest")
                if isinstance(canonical.get("artifact_manifest"), Mapping)
                else report.get("artifact_manifest")
            )
            encoded_pdf = formats.get("pdf")
            try:
                pdf = base64.b64decode(str(encoded_pdf or ""), validate=True)
            except Exception:
                pdf = b""
            stored_pdf_sha = _sha256(pdf) if pdf.startswith(b"%PDF") else ""
            expected_pdf_sha = _text(identity.get("pdf_sha256")) if isinstance(identity, Mapping) else ""
            exact_digests = isinstance(identity, Mapping) and all(
                _text(identity.get(key))
                for key in ("pdf_sha256", "canonical_json_sha256", "evidence_manifest_sha256")
            )
            checks = list(output.get("checks") or [])
            checks.extend(
                [
                    {
                        "id": "artifact_manifest_present",
                        "passed": isinstance(manifest, Mapping) and bool(manifest.get("manifest_id")),
                        "message": "Detached artifact manifest is retained.",
                    },
                    {
                        "id": "exact_artifact_digests_present",
                        "passed": exact_digests,
                        "message": "Exact PDF, canonical JSON, and manifest digests are retained.",
                    },
                    {
                        "id": "stored_pdf_digest_matches",
                        "passed": bool(stored_pdf_sha and expected_pdf_sha and stored_pdf_sha == expected_pdf_sha),
                        "message": "Stored PDF bytes match the exact draft digest submitted for approval.",
                    },
                    {
                        "id": "reviewer_role_present",
                        "passed": bool(_text(approval.get("reviewer_role"))),
                        "message": "Reviewer role is recorded.",
                    },
                    {
                        "id": "reviewer_authorized",
                        "passed": approval.get("reviewer_authorized") is True,
                        "message": "Reviewer authorization is explicitly confirmed.",
                    },
                ]
            )
            blockers = [item["message"] for item in checks if not item.get("passed")]
            output.update(
                {
                    "artifact_schema": "nico.final-review-validation.v2",
                    "status": "ready_for_human_decision" if not blockers else "blocked",
                    "ready_for_approval": not blockers,
                    "checks": checks,
                    "blockers": blockers,
                    "draft_artifact_identity": deepcopy(identity) if isinstance(identity, Mapping) else {},
                    "artifact_manifest_id": manifest.get("manifest_id") if isinstance(manifest, Mapping) else "",
                    "rule": "Approval requires an authorized reviewer and exact matching PDF, canonical JSON, and detached manifest digests.",
                }
            )
            return output

        setattr(final_review_validation, _VALIDATION_MARKER, True)
        setattr(final_review_validation, "_nico_previous", current_validation)
        workflow.final_review_validation = final_review_validation

    current_request = workflow.request_final_review
    if not getattr(current_request, _REQUEST_MARKER, False):

        @wraps(current_request)
        def request_final_review(payload: dict[str, Any]) -> dict[str, Any]:
            result = current_request(payload)
            approval = result.get("approval") if isinstance(result.get("approval"), dict) else None
            if approval:
                approval["reviewer_role"] = _text(payload.get("reviewer_role"))
                approval["reviewer_authorized"] = payload.get("reviewer_authorized") is True
                approval["residual_risk_acceptance"] = payload.get("residual_risk_acceptance")
                approval["reviewer_notes"] = _text(payload.get("reviewer_notes"))
                approval["exact_artifact_approval_required"] = True
                workflow.STORE.put("approvals", approval["approval_id"], approval)
                approval["review_validation"] = workflow.final_review_validation(approval)
                workflow.STORE.put("approvals", approval["approval_id"], approval)
                result["approval"] = approval
            return result

        setattr(request_final_review, _REQUEST_MARKER, True)
        setattr(request_final_review, "_nico_previous", current_request)
        workflow.request_final_review = request_final_review

    current_transition = workflow.transition_final_review
    if not getattr(current_transition, _TRANSITION_MARKER, False):

        @wraps(current_transition)
        def transition_final_review(
            approval_id: str,
            state: str,
            actor: str = "human_reviewer",
            note: str = "",
        ) -> dict[str, Any]:
            if str(state or "").strip().lower() == "approved":
                approval = workflow.STORE.get("approvals", approval_id)
                if not isinstance(approval, Mapping):
                    return {"status": "not_found", "approval_id": approval_id}
                if not _text(approval.get("reviewer_role")):
                    return {
                        "status": "blocked",
                        "error": "Reviewer role is required before exact-artifact approval.",
                        "approval_id": approval_id,
                    }
                if approval.get("reviewer_authorized") is not True:
                    return {
                        "status": "blocked",
                        "error": "Reviewer authorization must be explicitly confirmed before approval.",
                        "approval_id": approval_id,
                    }
                validation = workflow.final_review_validation(dict(approval))
                if not validation.get("ready_for_approval"):
                    return {
                        "status": "blocked",
                        "error": "Exact-artifact approval validation failed.",
                        "approval_id": approval_id,
                        "review_validation": validation,
                    }
            return current_transition(approval_id, state, actor=actor, note=note)

        setattr(transition_final_review, _TRANSITION_MARKER, True)
        setattr(transition_final_review, "_nico_previous", current_transition)
        workflow.transition_final_review = transition_final_review


def install_comprehensive_artifact_manifest_approval_v1() -> dict[str, Any]:
    from nico import client_report_completion_v2 as completion
    from nico import phase17_canonical_artifact_rebuild_v1 as phase17

    current = completion.finalize_client_report_package
    if not getattr(current, _FINALIZER_MARKER, False):

        @wraps(current)
        def finalize_client_report_package(package: Mapping[str, Any]) -> dict[str, Any]:
            # Preserve outer-callable lookup before evaluating the inner call.
            attach = attach_artifact_manifest
            result = current(package)
            with report_delivery_phase_scope("finalize_manifest_attach"):
                return attach(result)

        setattr(finalize_client_report_package, _FINALIZER_MARKER, True)
        setattr(finalize_client_report_package, "_nico_previous", current)
        completion.finalize_client_report_package = finalize_client_report_package
        phase17.finalize_client_report_package = finalize_client_report_package

    _patch_final_review_gate()
    _patch_final_review_workflow()
    return {
        "status": "installed",
        "version": VERSION,
        "manifest_schema": MANIFEST_SCHEMA,
        "approval_schema": APPROVAL_SCHEMA,
        "detached_manifest_binds_final_pdf": True,
        "detached_manifest_binds_canonical_json": True,
        "reviewer_role_required": True,
        "reviewer_authorization_required": True,
        "regeneration_invalidates_approval": True,
        "review_package_ready": True,
        "human_review_status": "pending",
        "client_delivery_status": "blocked",
        "client_delivery_allowed": False,
    }


__all__ = [
    "APPROVAL_SCHEMA",
    "MANIFEST_SCHEMA",
    "MAX_CLIENT_PDF_PAGES",
    "VERSION",
    "attach_artifact_manifest",
    "rebind_artifact_manifest",
    "install_comprehensive_artifact_manifest_approval_v1",
]
