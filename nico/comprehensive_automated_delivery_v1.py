from __future__ import annotations

import base64
import hashlib
import io
import json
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
    _report_package_view,
    assert_expected_review_artifact_identity,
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
    package = _report_package_view(record)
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
    report_language = _validate_status_canonical_identity(
        {**identity, "reports": package}, canonical_source,
    )["report_language"]
    for declaration in (identity.get("locale"), package.get("report_language"), package.get("locale")):
        if declaration not in (None, "") and _normalize_report_language(declaration) != report_language:
            raise ValueError("automated_delivery_retained_language_mismatch")
    if not pilot:
        from nico.final_score_delivery_v1 import require_final_seven_controls

        # Pass the exact selected JSON. The verifier checks the protected stage
        # once when it is the same object and compares any distinct projection.
        scores = require_final_seven_controls(record, canonical=canonical_source)
        if not isinstance(scores, Mapping):
            raise ValueError("ordinary_final_seven_controls_required")
    # No mutable reference to the protected package may escape in the result.
    package = deepcopy(dict(package))
    timestamp = str(
        authorized_at or datetime.now(UTC).replace(microsecond=0).isoformat()
    ).strip()
    source_pdf_sha = _sha256(source_pdf)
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
    if pilot:
        authorization.update(authorization_mode="private_download_test",
                             authorization_reason=DISCLOSURES[report_language])
    authorization["authorization_sha256"] = _sha256(_json_bytes(authorization))
    if pilot:
        receipt = render_receipt(locale=report_language, identity=identity, source_digest=source_pdf_sha)
        return _PreparedAutomatedPdf(receipt, authorization, package, identity["run_id"])
    authorized_pdf = build_authorized_report_pdf(
        source_pdf,
        identity=identity,
        delivery_authorization=authorization,
        source_pdf_sha256=source_pdf_sha,
        authorization_mode="automated",
        report_language=report_language,
    )

    from nico.ordinary_first_party_policy_v1 import verify_printed
    verify_printed(authorized_pdf, canonical_source, report_language)

    # Requester grants check both retained editions against one protected
    # revision in the store transaction, including retries of prepared grants.
    if not native_requester:
        from pypdf import PdfReader
        from nico.ordinary_delivery_scores import require_current_delivery_approval, verify_issued_scores
        reader = PdfReader(io.BytesIO(authorized_pdf), strict=True)
        cover = [line.strip() for line in reader.pages[1].extract_text().splitlines() if line.strip()]
        verify_issued_scores(reader, cover, report_language, scores)
        require_current_delivery_approval(record)
    return _PreparedAutomatedPdf(authorized_pdf, authorization, package, identity.get("run_id"))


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
            authorized_text(str(package.get("markdown") or ""), authorization_mode="automated")
        ),
        "04_nico_comprehensive_report.html": _entry_bytes(
            authorized_text(str(package.get("html") or ""), authorization_mode="automated")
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
