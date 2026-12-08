from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from nico.report_json_copy import deepcopy

from nico.comprehensive_decision_content_restoration_v67 import (
    restore_decision_content,
)
from nico.comprehensive_engagement_metadata_v1 import (
    _literal,
    display_identity_projection,
    normalize_comprehensive_engagement_metadata,
    verify_comprehensive_engagement_metadata,
)
from nico.comprehensive_finding_roadmap_v1 import bind_final_finding_roadmap
from nico.report_execution_provenance_e6 import bind_report_execution_provenance
from nico.comprehensive_finding_count_truth_v66 import (
    reconcile_finding_count_truth,
)
from nico.comprehensive_maturity_label_truth_v1 import (
    synchronize_maturity_label_truth,
)
from nico.comprehensive_post_readiness_maturity_truth_v2 import (
    install_post_readiness_maturity_truth,
)
from nico.comprehensive_post_readiness_report_contract_truth_v1 import (
    install_post_readiness_report_contract_truth,
)
from nico.comprehensive_report_content_render_v66 import (
    install_comprehensive_report_content_render_v66,
)
from nico.comprehensive_report_package import (
    VERSION as SOURCE_VERSION,
    _assessment,
    _canonical_hash,
    _now,
    _stage_summary,
    _text,
)
from nico.comprehensive_report_semantic_content_gate_v66 import (
    install_comprehensive_report_semantic_content_gate_v66,
)
from nico.comprehensive_spanish_publication_preflight_v93 import (
    assert_spanish_canonical_publication_preflight,
    install_spanish_publication_preflight_v93,
)
from nico.comprehensive_zero_finding_finality_truth_v1 import (
    install_comprehensive_zero_finding_finality_truth_v1,
)

POST_READINESS_MATURITY_TRUTH = install_post_readiness_maturity_truth()
POST_READINESS_REPORT_CONTRACT_TRUTH = (
    install_post_readiness_report_contract_truth()
)
ZERO_FINDING_FINALITY_TRUTH = (
    install_comprehensive_zero_finding_finality_truth_v1()
)

VERSION = "nico.comprehensive_canonical_report_source.v8"
_REQUIRED_IDENTITY_FIELDS = (
    "run_id",
    "repository",
    "commit_sha",
    "evidence_ledger_id",
    "customer_id",
    "project_id",
)
_FINAL_STAGE_ID = "final_comprehensive_report_generation"
_SERVICE_ID = "comprehensive"


def _decision_summary(identity, assessment, stages):
    """Resolve the installed decision renderer at its canonical integration seam."""
    from nico import comprehensive_report_package as report_package

    return report_package._decision_summary(identity, assessment, stages)


def _report_language(context: Mapping[str, Any]) -> str:
    identity = context.get("identity") if isinstance(context.get("identity"), Mapping) else {}
    for candidate in (
        identity.get("report_language"),
        context.get("report_language"),
        context.get("locale"),
    ):
        normalized = _text(candidate, 32).casefold().replace("_", "-")
        if normalized.startswith("es"):
            return "es-MX"
        if normalized.startswith("en"):
            return "en"
    return "en"


def _attach_engagement_identity(
    identity: dict[str, Any],
    context: Mapping[str, Any],
) -> None:
    """Project only verified client-supplied metadata into canonical identity.

    The durable engagement snapshot is the sole source for these display/context
    fields. Missing values remain absent and are never reconstructed from repository,
    customer/project scope IDs, or any later analysis stage. A snapshot whose stored
    digest does not verify is treated as unavailable rather than silently normalized.
    """

    raw_metadata = context.get("engagement_metadata")
    if not verify_comprehensive_engagement_metadata(raw_metadata):
        return
    engagement_metadata = normalize_comprehensive_engagement_metadata(raw_metadata)
    if not engagement_metadata:
        return

    projected = display_identity_projection(engagement_metadata)
    optional_identity = {
        "customer_name": projected.get("customer_name"),
        "project_name": projected.get("project_name"),
        "primary_technical_contact": projected.get("primary_technical_contact"),
        "access_method": engagement_metadata.get("access_method"),
        "authorized_scope": engagement_metadata.get("authorized_scope"),
    }
    limits = {
        "customer_name": 180,
        "project_name": 180,
        "primary_technical_contact": 600,
        "access_method": 1200,
        "authorized_scope": 4000,
    }
    for field, value in optional_identity.items():
        literal = _literal(value, limits[field])
        if literal:
            identity[field] = literal

    metadata_sha = _text(
        engagement_metadata.get("engagement_metadata_sha256"),
        128,
    )
    if metadata_sha:
        identity["engagement_metadata_sha256"] = metadata_sha


def _authorization_confirmed(stages: Mapping[str, Any]) -> bool:
    """Carry only the explicit authorization-stage decision into report truth."""

    stage = stages.get("authorization_and_scope")
    if not isinstance(stage, Mapping) or _text(stage.get("status"), 40).casefold() != "complete":
        return False
    evidence = stage.get("evidence") if isinstance(stage.get("evidence"), Mapping) else {}
    return bool(
        stage.get("authorization_confirmed") is True
        or evidence.get("authorization_confirmed") is True
    )


def _authorization_evidence(stages: Mapping[str, Any], commit_sha: str) -> dict[str, Any]:
    """Project attestation and observed access without claiming ownership evidence."""
    bindings = []
    for stage_id, field, revision_field in (
        ("immutable_repository_snapshot", "snapshot", "commit_sha"),
        ("repository_and_delivery_evidence", "repository_evidence", "snapshot_commit_sha"),
    ):
        stage = stages.get(stage_id) or {}
        record = stage.get(field) or {}
        if not isinstance(record, Mapping) or record.get(revision_field) != commit_sha:
            continue
        if field == "snapshot" and record.get("provider_access_observed") is not True:
            continue
        mode = record.get("provider_access_mode") or record.get("access_mode")
        credential = record.get("provider_credential_used", record.get("credential_used"))
        if mode in {"anonymous_public", "authenticated_read_only"} and type(credential) is bool:
            bindings.append((mode, credential))
    consistent = bool(bindings) and len(set(bindings)) == 1
    return {
        "requester_authorization_attestation": "confirmed" if _authorization_confirmed(stages) else "not_established",
        "repository_access_mode": bindings[0][0] if consistent else "unknown",
        "provider_credential_used": bindings[0][1] if consistent else None,
        "access_evidence_conflict": len(set(bindings)) > 1,
        "independent_authorization_verification": "not_established",
        "public_access_establishes_authorization": False,
        "provider_credential_establishes_ownership": False,
    }


def build_canonical_report_source(context: Mapping[str, Any]) -> dict[str, Any]:
    """Build the exact canonical report model without rendering legacy artifacts.

    Retained decision findings and exact-SHA production complexity hotspots are restored
    into canonical truth before hashing. For Spanish runs, the fully restored model is
    then preflighted through the same strict presentation translator before any client
    artifact renders. This ordering is required because generated finding prose can be
    created during restoration and therefore does not exist in raw prior-stage input.
    """

    identity = {
        field: _text(context.get(field), 180)
        for field in _REQUIRED_IDENTITY_FIELDS
    }
    missing = [field for field, value in identity.items() if not value]
    if missing:
        return {
            "status": "blocked",
            "reason": "canonical_report_identity_incomplete",
            "missing_identity_fields": missing,
            "human_review_required": True,
            "client_delivery_allowed": False,
        }

    _attach_engagement_identity(identity, context)

    report_language = _report_language(context)
    identity["report_language"] = report_language
    generated_at = _text(context.get("generated_at"), 80) or _now()
    identity["generated_at"] = generated_at
    identity["generation_timestamp"] = generated_at

    raw_stages = context.get("prior_stage_results")
    if not isinstance(raw_stages, Mapping) or not raw_stages:
        return {
            "status": "blocked",
            "reason": "canonical_report_stage_results_unavailable",
            **identity,
            "report_language": report_language,
            "locale": report_language,
            "human_review_required": True,
            "client_delivery_allowed": False,
        }

    stages, maturity_truth = synchronize_maturity_label_truth(raw_stages)
    # This is the production final-publication path. The legacy builder's
    # context wrapper is not called here, so retain the verified payload before
    # any renderer or canonical digest consumes the source.
    from nico.comprehensive_human_evidence_report_v2 import (
        _strict_context_snapshot, _inject_human_review_stages,
        install_comprehensive_human_evidence_report_v2,
    )
    install_comprehensive_human_evidence_report_v2()
    human_snapshot = _strict_context_snapshot(context)
    stages = _inject_human_review_stages(stages, human_snapshot)
    authorization_confirmed = _authorization_confirmed(stages)
    authorization_evidence = _authorization_evidence(stages, identity["commit_sha"])
    ordered = [
        _stage_summary(str(stage_id), result)
        for stage_id, result in stages.items()
        if isinstance(result, Mapping) and str(stage_id) != _FINAL_STAGE_ID
    ]
    from nico.comprehensive_human_evidence_report_v1 import _localize_retained_stage
    ordered = [
        _localize_retained_stage(stage, spanish=report_language == "es-MX")
        if stage["stage_id"] == "client_evidence_summary" or stage["stage_id"].startswith("client_human_evidence_")
        else stage for stage in ordered
    ]
    for stage in ordered:
        if stage.get("stage_id") == "authorization_and_scope":
            stage["authorization_evidence"] = deepcopy(authorization_evidence)
            stage.setdefault("structured_tables", []).append({
                "title": "Authorization and repository access evidence", "columns": ["Measure", "Value"],
                "rows": [[label, authorization_evidence[field]] for label, field in (
                    ("Requester authorization attestation", "requester_authorization_attestation"),
                    ("Repository access mode", "repository_access_mode"),
                    ("Provider credential used", "provider_credential_used"),
                    ("Independent NICO verification of ownership or third-party permission", "independent_authorization_verification"),
                )],
            })
    assessment = _assessment(dict(stages))
    assessment = dict(assessment)
    assessment["repository"] = identity["repository"]
    assessment["commit_sha"] = identity["commit_sha"]
    assessment["run_id"] = identity["run_id"]
    assessment["report_language"] = report_language
    assessment["locale"] = report_language
    assessment["maturity_label_truth"] = deepcopy(maturity_truth)

    canonical = {
        "human_report_export_schema": "nico.human_report_export.v1",
        "operator_approval_record_schema": "nico.operator_approved_presentation.v2",
        "reader_reference_schema": "nico.reader_references.v1",
        "report_truth_schema": "nico.report_truth.v2",
        "supplied_human_evidence": deepcopy(human_snapshot["human_evidence"]),
        "service_id": _SERVICE_ID,
        "authorization_confirmed": authorization_confirmed,
        "authorization_evidence": authorization_evidence,
        "identity": identity,
        "report_language": report_language,
        "locale": report_language,
        "generated_at": generated_at,
        "generation_timestamp": generated_at,
        "assessment": assessment,
        "stage_summaries": ordered,
        "maturity_label_truth": deepcopy(maturity_truth),
        "human_review_required": True,
        "client_delivery_allowed": False,
    }
    raw_engagement_metadata = context.get("engagement_metadata")
    if verify_comprehensive_engagement_metadata(raw_engagement_metadata):
        canonical["engagement_metadata"] = (
            normalize_comprehensive_engagement_metadata(raw_engagement_metadata)
        )
    canonical, assessment, decision_content_restoration = restore_decision_content(
        canonical,
        raw_stages=stages,
        assessment=assessment,
        commit_sha=identity["commit_sha"],
    )
    canonical["assessment"] = assessment
    canonical, finding_count_truth = reconcile_finding_count_truth(canonical)

    # Installation is explicit at the post-restoration canonical boundary so tests can
    # inspect the scanner independently and later v88 rebinds keep the fallback helper.
    spanish_preflight_installation = install_spanish_publication_preflight_v93()
    # Preflight rebinds the translator; reinstall the verified client-literal
    # guard afterwards so supplied text is not translated as NICO-authored prose.
    install_comprehensive_human_evidence_report_v2()
    canonical = bind_final_finding_roadmap(canonical, raw_stages=stages)
    canonical = bind_report_execution_provenance(canonical, raw_stages=stages)
    from nico.comprehensive_coverage_reconciliation_v1 import (
        SNAPSHOT_ACCOUNTING_TITLE, reconcile_report_coverage, snapshot_path_accounting,
    )
    canonical = reconcile_report_coverage(canonical)
    path_accounting = snapshot_path_accounting(stages, identity)
    coverage_owner = None
    for report_stage in canonical.get("stage_summaries") or ():
        if coverage_owner is None and report_stage.get("stage_id") == "repository_and_delivery_evidence":
            coverage_owner = report_stage
        tables = report_stage.get("structured_tables")
        if isinstance(tables, (list, tuple)):
            remaining_tables = [
                table for table in tables
                if not isinstance(table, Mapping) or table.get("title") != SNAPSHOT_ACCOUNTING_TITLE
            ]
            if len(remaining_tables) != len(tables):
                report_stage["structured_tables"] = remaining_tables
    if path_accounting is not None and coverage_owner is not None:
        coverage_owner["structured_tables"] = [
            *(coverage_owner.get("structured_tables") or ()), path_accounting,
        ]
    from nico.comprehensive_score_assurance_ledger_v45 import bind_source_security_assurance
    canonical = bind_source_security_assurance(canonical)
    # Bind the brief after the verified run-specific scanner inventory is available.
    # Resolve the installed summary renderer rather than retaining an early import.
    canonical["assessment"]["executive_summary"] = _decision_summary(
        identity, canonical["assessment"], list(canonical.get("stage_summaries") or [])
    )
    spanish_preflight = assert_spanish_canonical_publication_preflight(canonical)

    assessment = dict(canonical.get("assessment") or {})
    ordered = list(canonical.get("stage_summaries") or [])
    report_content_render = install_comprehensive_report_content_render_v66()
    semantic_content_gate = install_comprehensive_report_semantic_content_gate_v66()

    truth_sha = _canonical_hash(canonical)
    report_id = (
        "comprehensive_report_"
        + _canonical_hash({"identity": identity, "stages": ordered, "roadmap": canonical["roadmap"], "roadmap_truth": canonical["roadmap_truth"], "release_provenance": assessment.get("nico_release_provenance")})[:20]
    )
    package = {
        "service_id": _SERVICE_ID,
        "report_id": report_id,
        "report_language": report_language,
        "locale": report_language,
        "generated_at": generated_at,
        "generation_timestamp": generated_at,
        "json": canonical,
        "canonical_truth_sha256": truth_sha,
        "source_artifact_schema": SOURCE_VERSION,
        "canonical_only_source": True,
        "maturity_label_truth": deepcopy(maturity_truth),
        "decision_content_restoration": deepcopy(decision_content_restoration),
        "finding_count_truth": deepcopy(finding_count_truth),
        "spanish_publication_preflight_installation": deepcopy(
            spanish_preflight_installation
        ),
        "spanish_publication_preflight": deepcopy(spanish_preflight),
        "report_content_render": deepcopy(report_content_render),
        "semantic_content_gate": deepcopy(semantic_content_gate),
        "post_readiness_maturity_truth_installed": (
            POST_READINESS_MATURITY_TRUTH.get("bound") is True
        ),
        "post_readiness_report_contract_truth_installed": (
            POST_READINESS_REPORT_CONTRACT_TRUTH.get("bound") is True
        ),
        "zero_finding_finality_truth_installed": (
            ZERO_FINDING_FINALITY_TRUTH.get("bound") is True
        ),
        "legacy_markdown_rendered": False,
        "legacy_html_rendered": False,
        "legacy_pdf_rendered": False,
        "human_review_required": True,
        "client_delivery_allowed": False,
    }
    return {
        "status": "complete",
        "reason": "",
        "artifact_schema": VERSION,
        "service_id": _SERVICE_ID,
        "report_id": report_id,
        "report_language": report_language,
        "locale": report_language,
        "generated_at": generated_at,
        "generation_timestamp": generated_at,
        "report_package": package,
        "canonical_report": canonical,
        "assessment": assessment,
        "stage_summaries": ordered,
        "maturity_label_truth": deepcopy(maturity_truth),
        "decision_content_restoration": deepcopy(decision_content_restoration),
        "finding_count_truth": deepcopy(finding_count_truth),
        "spanish_publication_preflight_installation": deepcopy(
            spanish_preflight_installation
        ),
        "spanish_publication_preflight": deepcopy(spanish_preflight),
        "report_content_render": deepcopy(report_content_render),
        "semantic_content_gate": deepcopy(semantic_content_gate),
        "post_readiness_maturity_truth_installation": deepcopy(
            POST_READINESS_MATURITY_TRUTH
        ),
        "post_readiness_report_contract_truth_installation": deepcopy(
            POST_READINESS_REPORT_CONTRACT_TRUTH
        ),
        "zero_finding_finality_truth_installation": deepcopy(
            ZERO_FINDING_FINALITY_TRUTH
        ),
        "canonical_truth_sha256": truth_sha,
        "canonical_only_source": True,
        "single_artifact_render_required": True,
        **identity,
        "human_review_required": True,
        "client_delivery_allowed": False,
    }


__all__ = [
    "POST_READINESS_MATURITY_TRUTH",
    "POST_READINESS_REPORT_CONTRACT_TRUTH",
    "ZERO_FINDING_FINALITY_TRUTH",
    "VERSION",
    "build_canonical_report_source",
]
