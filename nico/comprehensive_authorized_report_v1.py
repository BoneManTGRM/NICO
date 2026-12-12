from __future__ import annotations

import io
from collections.abc import Mapping
from typing import Any

VERSION = "nico.comprehensive_authorized_report.v1"

AUTOMATED_AUTHORIZER_ROLE = "Automated technical assessment and delivery system"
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
        ["Approved source PDF SHA-256", source_pdf_sha256],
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
                "Sistema automatizado de evaluación técnica y entrega"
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
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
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


def requester_final_banner(language: str) -> str:
    if language == "es-MX":
        return "FINAL AUTORIZADO | VERIFICACIÓN AUTOMATIZADA REGISTRADA | ENTREGA AL CLIENTE AUTORIZADA"
    return "AUTHORIZED FINAL | AUTOMATED VERIFICATION RECORDED | CLIENT DELIVERY AUTHORIZED"


def _requester_labels(run_id: str, language: str) -> dict[str, str]:
    """Exact renderer-owned banners for the independently authorized derivative."""
    from nico.comprehensive_client_ready_projection_v1 import EN_BOUNDARY, ES_BOUNDARY

    spanish = language == "es-MX"
    boundary = ES_BOUNDARY if spanish else EN_BOUNDARY
    final = requester_final_banner(language)
    labels = {
        boundary: final,
        boundary.replace(" · ", " | "): final,
        f"NICO Comprehensive · {run_id} · {boundary}": f"NICO Comprehensive | {run_id} | {final}",
    }
    if spanish:
        labels.update({
            "BORRADOR AUTOMATIZADO | DECISIÓN HUMANA PENDIENTE | ENTREGA BLOQUEADA": final,
            "PAQUETE DE REVISIÓN LISTO · APROBACIÓN HUMANA PENDIENTE · ENTREGA AL CLIENTE BLOQUEADA": final,
            "Entrega al cliente: Bloqueada": "Entrega al cliente: Autorizada",
        })
    else:
        labels.update({
            "AUTOMATED DRAFT | HUMAN DECISION PENDING | CLIENT DELIVERY BLOCKED": final,
            "REVIEW PACKAGE READY · HUMAN APPROVAL PENDING · CLIENT DELIVERY BLOCKED": final,
            "Client delivery: Blocked": "Client delivery: Authorized",
        })
    return labels


def _requester_page(page, stream, *, cover, labels, language):
    """Edit only issued PDF labels, retaining the review artifact and its human gate."""
    from pypdf._cmap import get_encoding
    from pypdf.generic import ByteStringObject, TextStringObject

    spanish = language == "es-MX"
    cards = {
        (320.5, 625): ("Pendiente" if spanish else "Pending", "No"),
        (454.75, 625): ("Bloqueada", "Autorizada") if spanish else ("Blocked", "Authorized"),
        (42, 60): (("SOLO LECTURA · INSTANTÁNEA INMUTABLE · REVISIÓN HUMANA REQUERIDA",
                    "SOLO LECTURA | SIN AVAL HUMANO") if spanish else
                   ("READ-ONLY · IMMUTABLE SNAPSHOT · HUMAN REVIEW REQUIRED",
                    "READ-ONLY | IMMUTABLE SNAPSHOT | NO HUMAN REVIEW")),
        (42, 45): (("La entrega al cliente permanece bloqueada hasta la aprobación humana autorizada explícita",
                    "Entrega autorizada por NICO para el destinatario indicado") if spanish else
                   ("Client delivery remains blocked until explicit authorized human approval",
                    "NICO authorized delivery to the designated recipient")),
    } if cover else {}
    changed = False
    fonts = page["/Resources"].get("/Font", {})
    mappings = {}
    current = position = None
    saved = []
    operations = stream.operations
    for index, (args, op) in enumerate(operations):
        if op == b"q":
            saved.append(current)
        elif op == b"Q":
            current = saved.pop() if saved else None
        elif op == b"Tf":
            current = args[0]
        elif op == b"Tm":
            position = tuple(args[4:6])
        elif op in (b"BT", b"ET", b"Td", b"TD", b"T*"):
            position = None
        elif op == b"Tj" and current in fonts:
            # ReportLab uses subset codes for accented characters in the
            # isolated worker. Decode the actual font, never guess its bytes.
            value = args[0]
            raw = value.original_bytes if isinstance(value, TextStringObject) else bytes(value)
            if not 2 <= len(raw) <= 256:
                continue
            if current not in mappings:
                mappings[current] = get_encoding(fonts[current].get_object())
            encoding, glyphs = mappings[current]
            if not isinstance(encoding, dict):
                continue
            text = "".join(glyphs.get(char, char) for char in (encoding.get(b, chr(b)) for b in raw))
            replacement = labels.get(text)
            # A wrapped ReportLab banner can end in a second text show in
            # the same paragraph. Never replace a standalone "Blocked".
            rest = operations[index + 1:index + 5]
            if (not replacement and text.startswith(("BORRADOR AUTOMATIZADO ", "AUTOMATED DRAFT "))
                    and [op for _, op in rest] == [b"T*", b"Tj", b"T*", b"ET"]):
                suffix = rest[1][0]
                replacement = labels.get(f"{text} {suffix[0]}")
                if replacement:
                    suffix[0] = ByteStringObject(b"")
            if position in cards and text == cards[position][0]:
                replacement = cards.pop(position)[1]
            elif (position and 20 <= position[1] <= 32 and text in {
                    "NICO | Comprehensive client review | automated draft",
                    "NICO | exact-artifact review package | automated draft",
                    "NICO · compact finding register · automated draft",
                    "NICO | revisión integral del cliente | borrador automatizado",
                    "NICO | paquete de revisión del artefacto exacto | borrador automatizado",
                    "NICO · registro compacto de hallazgos · borrador automatizado",
            }):
                replacement = "NICO | Entrega automatizada autorizada" if spanish else "NICO | Authorized automated delivery"
            if replacement:
                # Reuse this font's own codes, including the Spanish accent
                # already present in the source authorization banner.
                codes = {}
                for code, glyph in encoding.items():
                    char = glyphs.get(glyph, glyph)
                    if len(char) == 1 and 0 <= code <= 255:
                        codes.setdefault(char, code)
                try:
                    encoded = bytes(codes[char] for char in replacement)
                except KeyError as exc:
                    raise ValueError("requester_pdf_label_encoding") from exc
                args[0] = ByteStringObject(encoded)
                changed = True
    if cards:
        raise ValueError("requester_pdf_cover_mismatch")
    if changed:
        page.replace_contents(stream)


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
        authorization_mode=authorization_mode,
        report_language=report_language,
    )
    source_writer = PdfWriter(clone_from=io.BytesIO(source_pdf))
    requester = authorization_mode == "automated" and delivery_authorization.get("authorizer_identity") == "NICO"
    labels = _requester_labels(identity["run_id"], report_language) if requester else {}
    for index_in_source, page in enumerate(source_writer.pages):
        stream = ContentStream(page.get_contents(), source_writer)
        if requester:
            _requester_page(page, stream, cover=index_in_source == 0, labels=labels, language=report_language)
            continue
        changed = False
        for operands, operator in stream.operations:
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
            page.replace_contents(stream)

    output = PdfWriter()
    for page in PdfReader(io.BytesIO(certificate)).pages:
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
