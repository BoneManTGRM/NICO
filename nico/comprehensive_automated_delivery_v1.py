from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from nico.comprehensive_authorized_report_v1 import (
    AUTOMATED_AUTHORIZATION_REASON,
    AUTOMATED_AUTHORIZER_ROLE,
    REQUESTER_AUTHORIZATION_REASON,
    authorized_text,
    build_authorized_report_pdf,
)
from nico.comprehensive_review_decision_v1 import (
    assert_expected_review_artifact_identity,
    report_package_from_record,
)

VERSION = "nico.comprehensive_automated_delivery.v1"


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


def _entry_bytes(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    return _json_bytes(value)


@dataclass(frozen=True)
class _PreparedAutomatedPdf:
    pdf_bytes: bytes
    authorization: dict[str, Any]
    source_package: dict[str, Any]
    filename_run_id: Any


def _prepare_automated_delivery_pdf(
    record: Mapping[str, Any],
    *,
    expected_artifact_identity: Mapping[str, Any],
    authorized_at: str | None = None,
    native_requester: bool = False,
    pilot: bool = False,
    original_evidence: Mapping[str, Any] | None = None,
) -> _PreparedAutomatedPdf:
    """Prepare exact authorized bytes only after the caller's review/eligibility gates.

    Reuse the same prepared edition for each format. This internal helper validates
    exact source identity, but does not decide automated-delivery eligibility.
    """
    from nico.ordinary_bundle_boundary_v2 import require_legacy_single_pdf
    require_legacy_single_pdf(record)

    if record.get("terminal") is not True or str(record.get("status") or "") != "review_required":
        raise ValueError("automated_delivery_requires_terminal_review_boundary")
    if record.get("human_review_completed") is True or record.get("client_delivery_allowed") is True:
        raise ValueError("automated_delivery_requires_unreleased_source_report")
    exact_identity = assert_expected_review_artifact_identity(
        record,
        expected_artifact_identity,
    )
    package = report_package_from_record(record)
    try:
        source_pdf = base64.b64decode(str(package.get("pdf_base64") or ""), validate=True)
    except Exception as exc:
        raise ValueError("automated_delivery_source_pdf_invalid") from exc
    if not source_pdf.startswith(b"%PDF"):
        raise ValueError("automated_delivery_source_pdf_invalid")

    identity = record.get("identity") if isinstance(record.get("identity"), Mapping) else {}
    # Bind the certificate's locale to this exact, already-retained edition.
    # It cannot be selected by a request option or a localized draft projection.
    from nico.comprehensive_same_run_locale_report_v1 import (
        _normalize_report_language,
        _validate_status_canonical_identity,
    )
    canonical_source = package.get("json")
    if not isinstance(canonical_source, Mapping):
        raise ValueError("automated_delivery_canonical_report_required")
    from nico.self_serve_candidate.pilot_receipt import DISCLOSURES, render_receipt, require_fixture_mode
    require_fixture_mode(record, canonical_source, pilot=pilot)
    if pilot and not native_requester:
        raise ValueError("requester_pilot_requires_native_issuer")
    report_binding = _validate_status_canonical_identity(
        {**identity, "reports": package}, canonical_source,
    )
    report_language = report_binding["report_language"]
    for declaration in (identity.get("locale"), package.get("report_language"), package.get("locale")):
        if declaration not in (None, "") and _normalize_report_language(declaration) != report_language:
            raise ValueError("automated_delivery_retained_language_mismatch")
    timestamp = str(
        authorized_at or datetime.now(UTC).replace(microsecond=0).isoformat()
    ).strip()
    source_pdf_sha = _sha256(source_pdf)
    if native_requester and not pilot:
        from nico.self_serve_candidate.report_evidence import edition_evidence

        current = edition_evidence(package, identity, source_pdf_sha)
        if (not isinstance(original_evidence, Mapping) or type(original_evidence.get("original_pdf_sha256")) is not str
                or not re.fullmatch("[0-9a-f]{64}", original_evidence["original_pdf_sha256"])):
            raise ValueError("requester_original_report_evidence_required")
        if any(original_evidence.get(key) != value for key, value in current.items()):
            raise ValueError("requester_edition_evidence_mismatch")
    authorization = {
        "artifact_schema": VERSION,
        "authorization_mode": "automated_policy",
        "status": "authorized",
        "human_reviewed": False,
        "security_certification": False,
        "authorizer_identity": "NICO" if native_requester else "SARA",
        "authorizer_role": AUTOMATED_AUTHORIZER_ROLE,
        "authorized_at": timestamp,
        "authorization_reason": REQUESTER_AUTHORIZATION_REASON if native_requester else AUTOMATED_AUTHORIZATION_REASON,
        "source_report_artifact_digest": exact_identity["report_artifact_digest"],
        "source_pdf_sha256": source_pdf_sha,
        "run_id": str(identity.get("run_id") or ""),
        "repository": str(identity.get("repository") or ""),
        "commit_sha": str(identity.get("commit_sha") or ""),
    }
    if native_requester:
        authorization.update(report_language=report_language, report_id=report_binding["report_id"],
                             evidence_ledger_id=report_binding["evidence_ledger_id"])
    if pilot:
        authorization.update(authorization_mode="private_download_test",
                             authorization_reason=DISCLOSURES[report_language])
        authorized_pdf = render_receipt(locale=report_language, identity=identity, source_digest=source_pdf_sha)
    else:
        if native_requester:
            authorization["assessment_evidence_sha256"] = original_evidence["assessment_evidence_sha256"]
            authorization["original_pdf_sha256"] = original_evidence["original_pdf_sha256"]
        authorized_pdf = build_authorized_report_pdf(
            source_pdf,
            identity=identity,
            delivery_authorization=authorization,
            source_pdf_sha256=source_pdf_sha,
            authorization_mode="automated",
            report_language=report_language,
        )
    if native_requester:
        authorization["final_pdf_sha256"] = _sha256(authorized_pdf)
        authorization["final_pdf_size_bytes"] = len(authorized_pdf)
    authorization["authorization_sha256"] = _sha256(_json_bytes(authorization))
    return _PreparedAutomatedPdf(authorized_pdf, authorization, package, identity.get("run_id"))


def _authorized_export_text(value: str) -> str:
    marker = "<!-- CLIENT DELIVERY BLOCKED · PENDING HUMAN APPROVAL -->"
    text = value.rstrip()
    if text.endswith(marker):
        value = text[:-len(marker)] + value[len(text):]
    for draft, final in (
        ("DRAFT — HUMAN REVIEW REQUIRED — CLIENT DELIVERY NOT AUTHORIZED",
         "AUTHORIZED FINAL · AUTOMATED VERIFICATION RECORDED · CLIENT DELIVERY AUTHORIZED"),
        ("BORRADOR AUTOMATIZADO · APROBACIÓN HUMANA PENDIENTE · ENTREGA AL CLIENTE BLOQUEADA",
         "FINAL AUTORIZADO · VERIFICACIÓN AUTOMATIZADA REGISTRADA · ENTREGA AL CLIENTE AUTORIZADA"),
    ):
        for wrapper in ("**{}**", '<p class="warning">{}</p>', '<span class="badge">{}</span>'):
            value = value.replace(wrapper.format(draft), wrapper.format(final))
    return authorized_text(value, authorization_mode="automated")


def build_automated_delivery_package(
    record: Mapping[str, Any],
    *,
    expected_artifact_identity: Mapping[str, Any],
    authorized_at: str | None = None,
) -> dict[str, Any]:
    prepared = _prepare_automated_delivery_pdf(
        record, expected_artifact_identity=expected_artifact_identity,
        authorized_at=authorized_at,
    )
    authorization = prepared.authorization
    package = prepared.source_package

    canonical_json = (
        deepcopy(dict(package.get("json")))
        if isinstance(package.get("json"), Mapping)
        else {}
    )
    canonical_json["authorized_delivery"] = deepcopy(authorization)
    canonical_json["human_review_required"] = False
    canonical_json["human_review_completed"] = False
    canonical_json["client_delivery_allowed"] = True
    canonical_json["client_facing_status"] = "authorized_automated_technical_assessment"

    entries = {
        "01_nico_comprehensive_report.pdf": prepared.pdf_bytes,
        "02_nico_comprehensive_report.json": _json_bytes(canonical_json),
        "03_nico_comprehensive_report.md": _entry_bytes(
            _authorized_export_text(str(package.get("markdown") or ""))
        ),
        "04_nico_comprehensive_report.html": _entry_bytes(
            _authorized_export_text(str(package.get("html") or ""))
        ),
        "05_findings.csv": _entry_bytes(package.get("findings_csv") or ""),
        "06_evidence.csv": _entry_bytes(package.get("evidence_csv") or ""),
        "07_automated_authorization.json": _json_bytes(authorization),
    }
    manifest = {
        "artifact_schema": VERSION,
        "status": "authorized",
        "client_facing_status": "authorized_automated_technical_assessment",
        "authorization_mode": "automated_policy",
        "human_reviewed": False,
        "human_review_required": False,
        "client_delivery_allowed": True,
        "source_report_artifact_digest": authorization["source_report_artifact_digest"],
        "artifacts": [
            {"path": path, "sha256": _sha256(content), "size_bytes": len(content)}
            for path, content in sorted(entries.items())
        ],
    }
    entries["08_manifest.json"] = _json_bytes(manifest)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content in sorted(entries.items()):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    payload = buffer.getvalue()
    return {
        "artifact_schema": VERSION,
        "status": "authorized",
        "client_facing_status": "authorized_automated_technical_assessment",
        "authorization_mode": "automated_policy",
        "human_reviewed": False,
        "human_review_required": False,
        "client_delivery_allowed": True,
        "filename": f"nico-comprehensive-{prepared.filename_run_id}-AUTHORIZED-AUTOMATED.zip",
        "zip_base64": base64.b64encode(payload).decode("ascii"),
        "zip_sha256": _sha256(payload),
        "zip_size_bytes": len(payload),
        "artifact_count": len(entries),
        "authorization": authorization,
        "manifest": manifest,
    }


__all__ = ["VERSION", "build_automated_delivery_package"]
