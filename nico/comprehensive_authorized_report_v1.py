from __future__ import annotations

import io
import re
from collections.abc import Mapping
from typing import Any

VERSION = "nico.comprehensive_authorized_report.v1"

AUTOMATED_AUTHORIZER_ROLE = "Automated technical assessment and delivery system"
SPANISH_AUTOMATED_AUTHORIZER_ROLE = "Sistema automatizado de evaluación técnica y entrega"
AUTOMATED_AUTHORIZATION_REASON = (
    "Exact artifact passed independent logical verification, deterministic compilation, "
    "immutable identity validation, and the zero-unresolved-review-work gate."
)
REQUESTER_AUTHORIZATION_REASON = (
    "The scanner, exact-source and operational review counts are verified zero. "
    "The delivery grant binds this edition to the approved requester, run, repository and commit."
)
_SPANISH_AUTOMATED_TITLE = "NICO Integral — EVALUACIÓN TÉCNICA AUTOMATIZADA AUTORIZADA"

_REPLACEMENTS = (
    (
        "APPROVED FINAL · HUMAN REVIEW RECORDED · DELIVERY CONTROLLED SEPARATELY",
        "AUTHORIZED FINAL · HUMAN REVIEW RECORDED · CLIENT DELIVERY AUTHORIZED",
    ),
    (
        "APPROVED FINAL | HUMAN REVIEW RECORDED | DELIVERY CONTROLLED SEPARATELY",
        "AUTHORIZED FINAL | HUMAN REVIEW RECORDED | CLIENT DELIVERY AUTHORIZED",
    ),
    (
        "APPROVED FINAL | HUMAN DECISION RECORDED | DELIVERY CONTROLLED SEPARATELY",
        "AUTHORIZED FINAL | HUMAN DECISION RECORDED | CLIENT DELIVERY AUTHORIZED",
    ),
    (
        "FINAL APROBADO · REVISIÓN HUMANA REGISTRADA · ENTREGA CONTROLADA POR SEPARADO",
        "FINAL AUTORIZADO · REVISIÓN HUMANA REGISTRADA · ENTREGA AL CLIENTE AUTORIZADA",
    ),
    ("DELIVERY CONTROLLED SEPARATELY", "CLIENT DELIVERY AUTHORIZED"),
    ("Delivery controlled separately", "Client delivery authorized"),
    ("Client delivery: Controlled separately", "Client delivery: Authorized"),
    ("ENTREGA CONTROLADA POR SEPARADO", "ENTREGA AL CLIENTE AUTORIZADA"),
    ("Entrega controlada por separado", "Entrega al cliente autorizada"),
    ("Entrega al cliente: Controlada por separado", "Entrega al cliente: Autorizada"),
)


def authorized_text(value: str, *, authorization_mode: str = "human") -> str:
    output = str(value or "")
    for previous, replacement in _REPLACEMENTS:
        output = output.replace(previous, replacement)
    if authorization_mode == "automated":
        # Replace full renderer banners before their shorter draft substrings.
        for separator in (" | ", " · "):
            for draft, final in (
                (
                    ("AUTOMATED DRAFT", "PENDING HUMAN APPROVAL", "CLIENT DELIVERY BLOCKED"),
                    ("AUTHORIZED FINAL", "AUTOMATED VERIFICATION RECORDED", "CLIENT DELIVERY AUTHORIZED"),
                ),
                (
                    ("BORRADOR AUTOMATIZADO", "APROBACIÓN HUMANA PENDIENTE", "ENTREGA AL CLIENTE BLOQUEADA"),
                    ("FINAL AUTORIZADO", "VERIFICACIÓN AUTOMATIZADA REGISTRADA", "ENTREGA AL CLIENTE AUTORIZADA"),
                ),
            ):
                output = output.replace(separator.join(draft), separator.join(final))
        for previous, replacement in (
            (
                "DRAFT · PENDING HUMAN APPROVAL · CLIENT DELIVERY BLOCKED",
                "AUTHORIZED FINAL · AUTOMATED VERIFICATION RECORDED · CLIENT DELIVERY AUTHORIZED",
            ),
            (
                "DRAFT | PENDING HUMAN APPROVAL | CLIENT DELIVERY BLOCKED",
                "AUTHORIZED FINAL | AUTOMATED VERIFICATION RECORDED | CLIENT DELIVERY AUTHORIZED",
            ),
            (
                "BORRADOR · APROBACIÓN HUMANA PENDIENTE · ENTREGA AL CLIENTE BLOQUEADA",
                "FINAL AUTORIZADO · VERIFICACIÓN AUTOMATIZADA REGISTRADA · ENTREGA AL CLIENTE AUTORIZADA",
            ),
            ("HUMAN REVIEW RECORDED", "AUTOMATED VERIFICATION RECORDED"),
            ("HUMAN DECISION RECORDED", "AUTOMATED VERIFICATION RECORDED"),
            ("Human review recorded", "Automated verification recorded"),
            ("REVISIÓN HUMANA REGISTRADA", "VERIFICACIÓN AUTOMATIZADA REGISTRADA"),
        ):
            output = output.replace(previous, replacement)
    return output


def _certificate_pdf(
    *,
    run_id: str,
    repository: str,
    commit_sha: str,
    authorizer: str,
    authorizer_role: str,
    authorized_at: str,
    authorization_reason: str,
    source_pdf_sha256: str,
    assessment_evidence_sha256: str | None = None,
    original_pdf_sha256: str | None = None,
    report_id: str | None = None,
    evidence_ledger_id: str | None = None,
    authorization_mode: str = "human",
    report_language: str = "en",
) -> bytes:
    from html import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    automated = authorization_mode == "automated"
    spanish_automated = automated and report_language == "es-MX"
    buffer = io.BytesIO()
    styles = getSampleStyleSheet()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        title=(
            _SPANISH_AUTOMATED_TITLE
            if spanish_automated else "NICO Comprehensive — Authorized Final"
        ),
        author="NICO",
        invariant=1,
    )
    rows = [
        ["Report status", "AUTHORIZED FINAL"],
        ["Client delivery", "AUTHORIZED"],
        ["Review mode", "AUTOMATED TECHNICAL ASSESSMENT" if automated else "HUMAN REVIEW"],
        ["Human reviewed", "NO" if automated else "YES"],
        ["Authorizer", authorizer],
        ["Authorizer role", authorizer_role],
        ["Authorized at", authorized_at],
        ["Run", run_id],
        ["Repository", repository],
        ["Commit", commit_sha],
        ["Source PDF SHA-256" if automated and authorizer == "NICO" else "Approved source PDF SHA-256", source_pdf_sha256],
    ]
    heading = (
        "NICO Comprehensive — AUTHORIZED AUTOMATED TECHNICAL ASSESSMENT"
        if automated else "NICO Comprehensive — AUTHORIZED FINAL"
    )
    delivery_heading = "CLIENT DELIVERY AUTHORIZED"
    delivery_status = "Delivery: Authorized"
    certificate_title = "Client Delivery Authorization Certificate"
    reason_title = "Authorization reason"
    policy_statement = (
        "SARA's independent logical verifier and NICO's deterministic artifact gates "
        "accepted the exact evidence-bound report under the disclosed automated-delivery policy. "
        "No human cybersecurity specialist reviewed or certified this report."
        if automated
        else "The named reviewer approved the exact evidence-bound report and the "
        "named delivery authorizer separately authorized this same artifact for client delivery."
    )
    if spanish_automated:
        rows = [
            ["Estado del informe", "FINAL AUTORIZADO"],
            ["Entrega al cliente", "AUTORIZADA"],
            ["Modo de revisión", "EVALUACIÓN TÉCNICA AUTOMATIZADA"],
            ["Revisión humana", "NO"],
            ["Autorizado por", authorizer],
            ["Función de quien autoriza", (
                SPANISH_AUTOMATED_AUTHORIZER_ROLE
                if authorizer_role == AUTOMATED_AUTHORIZER_ROLE else authorizer_role
            )],
            ["Fecha de autorización", authorized_at],
            ["Ejecución", run_id],
            ["Repositorio", repository],
            ["Revisión de código", commit_sha],
            ["SHA-256 del PDF de origen", source_pdf_sha256],
        ]
        heading = _SPANISH_AUTOMATED_TITLE
        delivery_heading = "ENTREGA AL CLIENTE AUTORIZADA"
        delivery_status = "Entrega: Autorizada"
        certificate_title = "Certificado de autorización de entrega al cliente"
        reason_title = "Motivo de la autorización"
        policy_statement = (
            "El verificador lógico independiente de SARA y los controles deterministas de NICO "
            "aceptaron el informe exacto vinculado a la evidencia conforme a la política de entrega "
            "automatizada declarada. Ningún especialista humano en ciberseguridad revisó ni certificó este informe."
        )
        if authorization_reason == AUTOMATED_AUTHORIZATION_REASON:
            authorization_reason = (
                "El artefacto exacto superó la verificación lógica independiente, "
                "la compilación determinista, la validación de identidad inmutable "
                "y el control de cero tareas de revisión pendientes."
            )
    if automated and authorizer == "NICO":
        if spanish_automated:
            policy_statement = (
                "NICO autoriza la entrega de esta edición según la política configurada para el solicitante. "
                "Ningún especialista humano en ciberseguridad revisó ni certificó este informe."
            )
            authorization_reason = (
                "NICO verificó que no hay tareas pendientes de revisión de analizadores, código fuente exacto "
                "u operaciones. El permiso de entrega vincula esta edición con el solicitante, la ejecución, "
                "el repositorio y la revisión de código autorizados."
            )
        else:
            policy_statement = (
                "NICO authorizes delivery of this edition under its policy for the authorized requester. "
                "No human cybersecurity specialist reviewed or certified this report."
            )
    if assessment_evidence_sha256 is not None:
        rows.extend([
            ["Informe" if spanish_automated else "Report", report_id],
            ["Registro de evidencia" if spanish_automated else "Evidence ledger", evidence_ledger_id],
            ["SHA-256 del PDF original" if spanish_automated else "Original PDF SHA-256", original_pdf_sha256],
        ])
        rows.append(["SHA-256 de la evidencia evaluada" if spanish_automated else "Assessment evidence SHA-256",
                     assessment_evidence_sha256])
    # The independent cover verifier reads the branded cover immediately after
    # this certificate. Leave room for the four additional native proof rows.
    vertical_padding = 3 if assessment_evidence_sha256 is not None else 5
    table = Table(rows, colWidths=[155, 315])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), vertical_padding),
                ("BOTTOMPADDING", (0, 0), (-1, -1), vertical_padding),
            ]
        )
    )
    story = [
        Paragraph(heading, styles["Title"]),
        Paragraph(delivery_heading, styles["Heading1"]),
        Paragraph(delivery_status, styles["Heading2"]),
        Paragraph(certificate_title, styles["Heading2"]),
        Spacer(1, 10),
        Paragraph(policy_statement, styles["BodyText"]),
        Spacer(1, 12),
        table,
        Spacer(1, 12),
        Paragraph(reason_title, styles["Heading3"]),
        Paragraph(escape(authorization_reason), styles["BodyText"]),
    ]
    document.build(story)
    return buffer.getvalue()


# Fixed left-hand lines from v2_dark_branded_cover._cover, by baseline.
_AUTOMATED_COVER_LINES = {
    "en": {
        60: ("READ-ONLY · IMMUTABLE SNAPSHOT · HUMAN REVIEW REQUIRED",
             "READ-ONLY · IMMUTABLE SNAPSHOT"),
        45: ("Client delivery remains blocked until explicit authorized human approval",
             "Client delivery authorized"),
    },
    "es-MX": {
        60: ("SOLO LECTURA · INSTANTÁNEA INMUTABLE · REVISIÓN HUMANA REQUERIDA",
             "SOLO LECTURA · INSTANTÁNEA INMUTABLE"),
        45: ("La entrega al cliente permanece bloqueada hasta la aprobación humana autorizada explícita",
             "La entrega al cliente queda autorizada"),
    },
}


# Match a complete renderer banner, including a line wrap within the banner.
# Ordinary prose mentioning a draft or blocked delivery remains valid evidence.
_DRAFT_BANNER = re.compile(
    r"^[^\S\n]*(?:(?:AUTOMATED\s+)?DRAFT\s+([·|])\s+PENDING\s+HUMAN\s+APPROVAL\s+\1\s+CLIENT\s+DELIVERY\s+BLOCKED"
    r"|BORRADOR\s+AUTOMATIZADO\s+([·|])\s+APROBACIÓN\s+HUMANA\s+PENDIENTE\s+\2\s+ENTREGA\s+AL\s+CLIENTE\s+BLOQUEADA"
    r"|BORRADOR\s+·\s+APROBACIÓN\s+HUMANA\s+PENDIENTE\s+·\s+ENTREGA\s+AL\s+CLIENTE\s+BLOQUEADA)[^\S\n]*$",
    re.MULTILINE,
)


def _has_draft_banner(text, draft_footers):
    return _DRAFT_BANNER.search(text) is not None or any(
        line.strip() in draft_footers for line in text.splitlines()
    )


def _automated_draft_labels(run_id: str) -> set[str]:
    from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY

    return {
        f"NICO Comprehensive · {run_id} · {boundary}" for boundary in (EN_BOUNDARY, ES_BOUNDARY)
    }


def _authorize_cover_lines(page, stream, writer, language):
    from copy import copy
    from pypdf.generic import ByteStringObject, ContentStream, NameObject, TextStringObject

    lines = _AUTOMATED_COVER_LINES.get(language, {})
    if not lines or "NICO COMPREHENSIVE" not in (page.extract_text() or "").splitlines():
        return False
    ops = stream.operations
    changed = False
    for i, (matrix, op) in enumerate(ops):
        if (op != b"Tm" or i == 0 or ops[i - 1][1] != b"BT" or len(matrix) != 6
                or tuple(matrix[:5]) != (1, 0, 0, 1, 42) or matrix[5] not in lines):
            continue
        # drawString emits a single text object. Embedded fonts may set Tf/TL
        # inside it. Do not touch a fragment of a compound or unrelated line.
        j = i + 1
        while j < len(ops) and ops[j][1] in (b"Tf", b"TL"):
            j += 1
        if [operator for _, operator in ops[j:j + 3]] != [b"Tj", b"T*", b"ET"]:
            continue
        operands = ops[j][0]
        old, new = lines[matrix[5]]
        # Decode this show in the page's own font resources. Other text and
        # form XObjects cannot supply the matching sentence.
        view = copy(page)
        isolated = ContentStream(None, writer)
        isolated_ops = [(args, operator) for k, (args, operator) in enumerate(ops)
                        if k == j or operator not in (b"Tj", b"TJ", b"'", b'"', b"Do")]
        isolated.operations = isolated_ops
        view[NameObject("/Contents")] = isolated
        if (view.extract_text() or "").strip() != old:
            continue
        operand = operands[0]
        raw = operand.original_bytes if isinstance(operand, TextStringObject) else bytes(operand)
        if len(raw) != len(old):
            raise ValueError("authorized_cover_line_encoding_unknown")
        # Both replacements reuse glyphs from the same line, including accented
        # letters. Preserve its subset encoding and verify the resulting text.
        glyphs = dict(zip(old, raw))
        replacement = ByteStringObject(bytes(glyphs[c] for c in new))
        operands[0] = replacement
        # The extractor may have serialized its private view on the first read.
        isolated.operations = isolated_ops
        if (view.extract_text() or "").strip() != new:
            raise ValueError("authorized_cover_line_encoding_unknown")
        changed = True
    return changed


def _cover_text_at_positions(view):
    found = {}

    def visit(text, cm, tm, _font, _size):
        xy = tuple(tm[4:6])
        if text.strip() and tuple(cm) == (1, 0, 0, 1, 0, 0):
            found.setdefault(xy, []).append(text.strip())

    view.extract_text(visitor_text=visit)
    return found

def _finalize_automated_cover_cards(page, stream, language: str) -> bool:
    """Update only the two status cards drawn by v2_dark_branded_cover._cover."""
    from copy import copy
    from pypdf.generic import ByteStringObject, NameObject

    spanish = language == "es-MX"
    cards = {
        320.5: ("REVISIÓN HUMANA", "Pendiente", "No") if spanish else ("HUMAN REVIEW", "Pending", "No"),
        454.75: ("ENTREGA AL CLIENTE", "Bloqueada", "Autorizada") if spanish else ("CLIENT DELIVERY", "Blocked", "Authorized"),
    }

    before = _cover_text_at_positions(page)
    if before.get((42, 704)) != ["NICO COMPREHENSIVE"]:
        return False
    if not any(before.get((x, 649)) == [label] for x, (label, _, _) in cards.items()):
        return False
    ops = stream.operations
    for x, (label, draft, final) in cards.items():
        if before.get((x, 649)) != [label] or before.get((x, 625)) != [draft]:
            raise ValueError("automated_cover_status_card_mismatch")
        # ReportLab drawString emits one standalone text object. Match the
        # exact value position; other uses of Pending or Blocked stay intact.
        positions = []
        for i, (args, operator) in enumerate(ops):
            if (operator != b"Tm" or tuple(args) != (1, 0, 0, 1, x, 625)
                    or i == 0 or ops[i - 1][1] != b"BT"):
                continue
            j = i + 1
            while j < len(ops) and ops[j][1] in (b"Tf", b"TL"):
                j += 1
            if [op for _, op in ops[j:j + 3]] == [b"Tj", b"T*", b"ET"]:
                positions.append(j)
        if len(positions) != 1:
            raise ValueError("automated_cover_status_card_mismatch")
        ops[positions[0]][0][0] = ByteStringObject(final.encode("ascii"))
    stream.operations = ops
    view = copy(page)
    view[NameObject("/Contents")] = stream
    after = _cover_text_at_positions(view)
    if any(after.get((x, 625)) != [final] for x, (_, _, final) in cards.items()):
        raise ValueError("automated_cover_status_card_encoding")
    return True


def build_authorized_report_pdf(
    source_pdf: bytes,
    *,
    identity: Mapping[str, Any],
    delivery_authorization: Mapping[str, Any],
    source_pdf_sha256: str,
    authorization_mode: str = "human",
    report_language: str = "en",
) -> bytes:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ByteStringObject, ContentStream, TextStringObject

    if not source_pdf.startswith(b"%PDF"):
        raise ValueError("authorized_report_source_pdf_invalid")
    certificate = _certificate_pdf(
        run_id=str(identity.get("run_id") or ""),
        repository=str(identity.get("repository") or ""),
        commit_sha=str(identity.get("commit_sha") or ""),
        authorizer=str(delivery_authorization.get("authorizer_identity") or ""),
        authorizer_role=str(delivery_authorization.get("authorizer_role") or ""),
        authorized_at=str(delivery_authorization.get("authorized_at") or ""),
        authorization_reason=str(delivery_authorization.get("authorization_reason") or ""),
        source_pdf_sha256=source_pdf_sha256,
        assessment_evidence_sha256=delivery_authorization.get("assessment_evidence_sha256"),
        original_pdf_sha256=delivery_authorization.get("original_pdf_sha256"),
        report_id=delivery_authorization.get("report_id"),
        evidence_ledger_id=delivery_authorization.get("evidence_ledger_id"),
        authorization_mode=authorization_mode,
        report_language=report_language,
    )
    source_writer = PdfWriter(clone_from=io.BytesIO(source_pdf))
    draft_labels = (_automated_draft_labels(str(identity.get("run_id") or ""))
                    if authorization_mode == "automated" else None)
    for index_in_source, page in enumerate(source_writer.pages):
        cover_cards = False
        footer_expectations = set()
        if draft_labels is not None:
            source_lines = {line.strip() for line in page.extract_text().splitlines()}
            footer_expectations = {
                authorized_text(line, authorization_mode="automated")
                for line in draft_labels.intersection(source_lines)
            }
        stream = ContentStream(page.get_contents(), source_writer)
        changed = False
        if authorization_mode == "automated" and index_in_source == 0:
            cover_cards = _finalize_automated_cover_cards(page, stream, report_language)
            changed = cover_cards
            if _authorize_cover_lines(page, stream, source_writer, report_language):
                changed = True
        operations = stream.operations
        for operands, operator in operations:
            if operator in {b"Tj", b"'", b'"'}:
                targets = operands
            elif operator == b"TJ" and operands:
                targets = operands[0]
            else:
                continue
            for index, operand in enumerate(targets):
                if isinstance(operand, TextStringObject):
                    original = str(operand)
                    updated = authorized_text(original, authorization_mode=authorization_mode)
                    normalized = original.strip().casefold()
                    if updated == original and normalized == "controlled":
                        updated = "Authorized"
                    elif updated == original and normalized == "controlada":
                        updated = "Autorizada"
                    if updated != original:
                        targets[index] = TextStringObject(updated)
                        changed = True
                elif isinstance(operand, ByteStringObject):
                    raw = bytes(operand)
                    for encoding in ("utf-8", "latin-1"):
                        try:
                            decoded = raw.decode(encoding)
                        except UnicodeDecodeError:
                            continue
                        updated = authorized_text(decoded, authorization_mode=authorization_mode)
                        if updated != decoded:
                            targets[index] = ByteStringObject(updated.encode(encoding))
                            changed = True
                        break
        if changed:
            if draft_labels is not None:
                # Cover readback can serialize the stream before the footer is edited.
                stream.operations = operations
            page.replace_contents(stream)
        if draft_labels is not None:
            text = page.extract_text()
            if (_has_draft_banner(text, draft_labels)
                    or not footer_expectations.issubset(line.strip() for line in text.splitlines())):
                raise ValueError("automated_pdf_delivery_label_mismatch")
            if cover_cards:
                from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY

                boundary = ES_BOUNDARY if report_language == "es-MX" else EN_BOUNDARY
                shown = _cover_text_at_positions(page)
                expected = {
                    (42, 75): authorized_text(boundary, authorization_mode="automated"),
                    (320.5, 625): "No",
                    (454.75, 625): "Autorizada" if report_language == "es-MX" else "Authorized",
                }
                for y, (_, final) in _AUTOMATED_COVER_LINES[report_language].items():
                    expected[42, y] = final
                if any(shown.get(position) != [value] for position, value in expected.items()):
                    raise ValueError("automated_pdf_cover_label_mismatch")

    output = PdfWriter()
    certificate_pages = PdfReader(io.BytesIO(certificate)).pages
    if delivery_authorization.get("assessment_evidence_sha256") is not None and len(certificate_pages) != 1:
        raise ValueError("requester_authorization_certificate_page_count")
    for page in certificate_pages:
        output.add_page(page)
    if authorization_mode == "automated":
        # Import the report as one document, not as independent pages: the latter
        # drops bookmarks and cannot offset their destinations after the certificate.
        rewritten = io.BytesIO()
        source_writer.write(rewritten)
        rewritten.seek(0)
        output.append(PdfReader(rewritten), import_outline=True)
    else:
        for page in source_writer.pages:
            output.add_page(page)
    output.add_metadata(
        {
            "/Title": (
                _SPANISH_AUTOMATED_TITLE
                if authorization_mode == "automated" and report_language == "es-MX"
                else "NICO Comprehensive — Authorized Automated Technical Assessment"
                if authorization_mode == "automated"
                else "NICO Comprehensive — Authorized Final"
            ),
            "/Author": "NICO",
            "/Producer": "NICO deterministic delivery-authorized report finalizer",
        }
    )
    buffer = io.BytesIO()
    output.write(buffer)
    return buffer.getvalue()


__all__ = ["VERSION", "authorized_text", "build_authorized_report_pdf"]
