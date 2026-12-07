"""Evidence commitment for private, automated editions of one accepted report."""
import base64
from hashlib import sha256

from nico.comprehensive_api_controller import _canonical_truth_hash_integrity_bound
from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
from nico.comprehensive_review_decision_v1 import report_package_from_record
from nico.comprehensive_same_run_locale_report_v1 import _assessment_truth_projection, _validate_status_canonical_identity
from nico.retained_section_measurements_v1 import require_requester_measurement_claims

VERSION = "nico.requester-report-evidence.v1"


def edition_evidence(package, identity, pdf_sha256):
    canonical = package["json"]
    binding = _validate_status_canonical_identity({**identity, "reports": package}, canonical)
    if package.get("pdf_sha256") != pdf_sha256 or not _canonical_truth_hash_integrity_bound(package, canonical):
        raise ValueError("requester_report_source_seal_mismatch")
    require_requester_measurement_claims(canonical)
    return {
        "version": VERSION,
        "assessment_evidence_sha256": canonical_sha256(_assessment_truth_projection(canonical)),
        "report_id": binding["report_id"],
        "evidence_ledger_id": binding["evidence_ledger_id"],
    }


def original_report_evidence(record):
    package = report_package_from_record(record)
    pdf = base64.b64decode(package["pdf_base64"], validate=True)
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("requester_report_source_pdf_invalid")
    digest = sha256(pdf).hexdigest()
    return {**edition_evidence(package, record["identity"], digest), "original_pdf_sha256": digest}
