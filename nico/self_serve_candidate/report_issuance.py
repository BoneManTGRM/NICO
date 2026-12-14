"""Prepare and activate recipient-bound NICO report editions under scoped issuer authority."""
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from nico import comprehensive_api_routes as ordinary
from nico.comprehensive_automated_delivery_v1 import _prepare_automated_delivery_pdf
from nico.comprehensive_localized_edition_v1 import _context
from nico.comprehensive_review_decision_v1 import (
    assert_expected_review_artifact_identity, report_package_from_record, review_artifact_identity,
)
from nico.comprehensive_same_run_locale_report_v1 import _assemble_target, _validate_status_canonical_identity

from .bilingual_seal import RetainedEdition
from .download_binding import DownloadUnavailable, Principal
from .issuer_policy import IssuerPolicy, bound_native_policy, current_native_policy, native_issuer_origin
from .issuer_worker import _verify_certificate
from .pilot_receipt import require_fixture_mode
from .prefill_http import _read_form
from .report_store import PreparationInProgress
from .run_identity import is_requester_run_id
from .sealed_readback import SealedPdf

_PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
_LANGUAGES = ("en", "es-MX")


class _Issuance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    recipient_actor_id: Annotated[int, Field(gt=0, lt=2**63)]
    policy_scope: IssuerPolicy
    expected_artifact_identity: dict
    automated_authorization_confirmed: bool
    exact_artifact_confirmed: bool
    automated_disclosure_confirmed: bool


class _Discovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    policy_scope: IssuerPolicy
    after: Annotated[str, Field(pattern=r"^comprun_5251[0-9a-f]{28}$", max_length=40)] | None = None


class _Seal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size: Annotated[int, Field(gt=4, le=16 * 1024 * 1024)]


class _Activation(_Issuance):
    editions: dict[Literal["en", "es-MX"], _Seal]


class _Revocation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: Annotated[int, Field(gt=0, lt=2**31)]


def _native_cover_scores(record, canonical):
    from nico.native_automated_issuance import _native_inputs

    if not _native_inputs(record["stage_results"], canonical, record["identity"]["commit_sha"]):
        return None
    # The renderer has legacy display fallbacks. Neither missing score can
    # be inferred from the other when authorizing a new native edition.
    assessment = canonical["assessment"]
    values = (assessment.get("technical_score"), assessment.get("canonical_evidence_adjusted_score"))
    if any(type(value) not in (int, float) or not 0 <= value <= 100 for value in values):
        raise ValueError("native_report_scores_unverified")
    return tuple(round(value) for value in values)


def _native_edition_evidence(canonical):
    # Matching cover scores can hide different weights or assurance factors.
    # Compare the numeric control ledger independently of localized labels.
    from nico.comprehensive_final_artifact_truth_v54 import weighted_score_diagnostics

    from nico.comprehensive_final_artifact_truth_v54_compat import _strict_truth_package
    from nico.native_automated_issuance import _native_rows

    assessment = canonical["assessment"]
    register = assessment["canonical_scanner_finding_register"]
    findings = sorted((item for item in register["findings"] if item["scanner"] == "cppcheck"),
                      key=lambda item: item["raw_fingerprint"])
    # Historical unweighted reports use the existing exact section-score
    # projection. A protected release must always carry its weighted ledger.
    protected = any(row.get("worker_provenance", {}).get("worker_release") for row in _native_rows(canonical))
    if not protected and not _strict_truth_package(canonical) and "scoring_weights" not in assessment:
        return None, findings
    diagnostics = weighted_score_diagnostics(canonical)
    if diagnostics.get("matches") is not True or not diagnostics.get("rows"):
        raise ValueError("native_score_ledger_unverified")
    section_ids = [row.get("section_id") for row in diagnostics["rows"]]
    if (any(not isinstance(key, str) or not key.strip() for key in section_ids)
            or len(set(section_ids)) != len(section_ids)):
        raise ValueError("native_score_ledger_unverified")
    controls = sorted(diagnostics["rows"], key=lambda row: row["section_id"])
    return controls, findings


def _sealed_pair(record, payload, *, pilot=False):
    from nico.report_preview_labels_v1 import native_output_summary

    source = record["identity"]["report_language"]
    if source not in _LANGUAGES:
        raise ValueError("invalid_report_language")
    expected = assert_expected_review_artifact_identity(record, payload["expected_artifact_identity"])
    other = "es-MX" if source == "en" else "en"
    package = report_package_from_record(record)
    scores = None if pilot else _native_cover_scores(record, package["json"])
    source_id = _validate_status_canonical_identity(
        {**record["identity"], "reports": package}, package["json"],
    )["report_id"]
    if pilot:
        from nico.comprehensive_same_run_locale_report_v1 import _assessment_truth_projection, _validate_localized_package
        from .pilot_receipt import fixture_package, require_fixture_mode

        # Both pilot editions describe the same unassessed fixture. The full
        # assessment renderer can legitimately add score and review chapters.
        require_fixture_mode(record, package["json"], pilot=True)
        localized = fixture_package({**record["identity"], "report_language": other}, record["created_at"])
        _validate_localized_package(_assessment_truth_projection(package["json"]), localized)
    else:
        localized = _assemble_target(package["json"], other)
        if scores is not None and _native_edition_evidence(package["json"]) != _native_edition_evidence(localized["json"]):
            raise ValueError("native_edition_evidence_mismatch")
    # The locale renderer returns a package built from canonical JSON. Carry
    # the validated source report ID when the outer envelope omits that field.
    localized.setdefault("report_id", source_id)
    if localized["report_id"] != source_id:
        raise ValueError("localized_report_identity_mismatch")
    # The source and the projection have different package hashes. Keep the
    # original immutable and run the same preapproval gates on the translated edition.
    context = _context(record, {
        "report_language": other, "report_package": localized,
        "state": {key: record[key] for key in (
            "revision", "status", "terminal", "human_review_required", "human_review_completed",
            "client_delivery_allowed", "updated_at", "review_history",
        ) if key in record},
    })
    localized_identity = review_artifact_identity(context)
    if localized_identity["artifact_digests"]["pdf"] == expected["artifact_digests"]["pdf"]:
        raise ValueError("requester_report_sources_not_distinct")
    ordinary.require_automated_delivery_authorization(
        context, {**payload, "expected_artifact_identity": localized_identity}, pilot=pilot,
    )
    pair = []
    for language, edition, identity in (
        (source, record, expected), (other, context, localized_identity),
    ):
        prepared = _prepare_automated_delivery_pdf(
            edition, expected_artifact_identity=identity, native_requester=True, pilot=pilot,
        )
        content = prepared.pdf_bytes
        source_digest = identity["artifact_digests"]["pdf"]["sha256"]
        if (prepared.authorization["source_pdf_sha256"] != source_digest
                or prepared.authorization["source_report_artifact_digest"] != identity["report_artifact_digest"]):
            raise ValueError("requester_report_source_mismatch")
        # Match the printed source seal to the exact edition authorized by the
        # renderer, before retaining either private PDF.
        _verify_certificate(content, locale=language, run_id=record["identity"]["run_id"],
                            repository=record["identity"]["repository"],
                            commit_sha=record["identity"]["commit_sha"], pilot=pilot,
                            source_pdf_sha256=source_digest, native_scores=scores,
                            native_summary=native_output_summary(package["json"], spanish=language == "es-MX")
                            if scores is not None else None)
        pair.append(RetainedEdition(language, SealedPdf(sha256(content).hexdigest(), len(content)),
                                    content, source_pdf_sha256=source_digest))
    if pair[0].binding.sha256_hex == pair[1].binding.sha256_hex:
        raise ValueError("requester_report_editions_not_distinct")
    return tuple(pair)


def requester_issuance_router(store, *, automatic=False, pilot=False) -> APIRouter:
    router = APIRouter(prefix="/internal/requester-reports", include_in_schema=False)

    if not automatic or store.pilot != pilot:
        return router

    def source(request, run_id):
        if not is_requester_run_id(run_id):
            raise DownloadUnavailable()
        service = ordinary._service(ordinary._controller(request))
        reservation = service.load_public_intake(run_id) or {}
        binding = reservation.get("payload", {}).get("requester_binding", {})
        actor = binding.get("actor_id")
        if reservation.get("status") != "accepted" or type(actor) is not int or actor <= 0:
            raise DownloadUnavailable()
        record = service.load_read_only(run_id)
        if record["identity"]["run_id"] != run_id or record["identity"]["commit_sha"] != binding["source_commit"]:
            raise DownloadUnavailable()
        package = report_package_from_record(record)
        require_fixture_mode(record, package.get("json"), pilot=pilot)
        return record, actor

    def operate(request, run_id, operation, form):
        policy = form.policy_scope if isinstance(form, _Issuance) else current_native_policy()
        if not bound_native_policy(request, policy):
            raise DownloadUnavailable()
        if operation == "revoke":
            if not store.revoke_pair(run_id=run_id, revision=form.revision, policy=policy,
                                     authorize=lambda: bound_native_policy(request, policy)):
                raise DownloadUnavailable()
            return {"state": "revoked"}
        record, actor = source(request, run_id)
        if actor != policy.recipient_actor_id:
            raise DownloadUnavailable()
        recipient = Principal("https://github.com", str(actor))
        if operation == "inspect":
            if not policy.matches(store.bound_run(run_id, recipient)):
                raise DownloadUnavailable()
            return {"recipient_actor_id": actor, "expected_artifact_identity": review_artifact_identity(record),
                    "repository": record["identity"]["repository"], "commit_sha": record["identity"]["commit_sha"]}
        if actor != form.recipient_actor_id:
            raise DownloadUnavailable()
        payload = form.model_dump()
        identity = assert_expected_review_artifact_identity(record, form.expected_artifact_identity)
        ordinary.require_automated_delivery_authorization(record, payload, pilot=pilot)
        if operation.startswith("read-"):
            locale = operation.removeprefix("read-")
            if locale not in _LANGUAGES:
                raise DownloadUnavailable()
            edition = store.read_prepared(record=record, recipient=recipient, policy=form.policy_scope, locale=locale)
            return Response(edition.content, media_type="application/pdf",
                            headers={**_PRIVATE, "Content-Language": locale, "X-Content-Type-Options": "nosniff"})
        if operation == "activate":
            if set(form.editions) != set(_LANGUAGES):
                raise DownloadUnavailable()
            expected = {lang: SealedPdf(seal.sha256, seal.size) for lang, seal in form.editions.items()}
            from nico.report_preview_labels_v1 import native_output_summary

            canonical = report_package_from_record(record)["json"]
            scores = None if pilot else _native_cover_scores(record, canonical)
            if scores is not None:
                _native_edition_evidence(canonical)
            # Resume from the sealed bytes. The original PDF is independently
            # bound by the inspected revision. The translated source must be
            # distinct even if two different certificates were attached.
            pair = store.prepared_pair(record=record, recipient=recipient, policy=form.policy_scope)
            if {item.locale: item.binding for item in pair} != expected:
                raise DownloadUnavailable()
            sources = {}
            for item in pair:
                sources[item.locale] = _verify_certificate(
                    item.content, locale=item.locale, run_id=run_id, pilot=pilot,
                    repository=record["identity"]["repository"], commit_sha=record["identity"]["commit_sha"],
                    native_scores=scores, native_summary=native_output_summary(canonical, spanish=item.locale == "es-MX")
                    if scores is not None else None,
                )
            if (sources[record["identity"]["report_language"]] != identity["artifact_digests"]["pdf"]["sha256"]
                    or sources["en"] == sources["es-MX"]):
                raise DownloadUnavailable()
            store.activate_pair(record=record, recipient=recipient, expected=expected, policy=form.policy_scope,
                                printed_sources=sources,
                                authorize=lambda: bound_native_policy(request, form.policy_scope))
            return {"state": "active", "human_reviewed": False}
        def render():
            if not bound_native_policy(request, form.policy_scope):
                raise DownloadUnavailable()
            pair = _sealed_pair(record, payload, pilot=pilot)
            if not bound_native_policy(request, form.policy_scope):
                raise DownloadUnavailable()
            return pair

        seals = store.prepare_pair(record=record, recipient=recipient, render=render, policy=form.policy_scope)
        return {"editions": seals, "human_reviewed": False}

    @router.post("/candidates")
    async def candidates(request: Request):
        if not native_issuer_origin(request) or request.url.query:
            return JSONResponse({"reason": "issuer_required"}, status_code=403, headers=_PRIVATE)
        form = await _read_form(request, _Discovery)
        if isinstance(form, Response):
            return form
        try:
            if not await run_in_threadpool(bound_native_policy, request, form.policy_scope):
                return JSONResponse({"reason": "issuer_required"}, status_code=403, headers=_PRIVATE)
            page = await run_in_threadpool(store.candidate_page, form.policy_scope, form.after)
        except Exception:
            return JSONResponse({"reason": "candidates_unavailable"}, status_code=503, headers=_PRIVATE)
        return JSONResponse(page, headers=_PRIVATE)

    @router.api_route("/{run_id}/{operation}", methods=["GET", "POST"])
    async def issuance(request: Request, run_id: str, operation: Literal["inspect", "prepare", "activate", "revoke", "read-en", "read-es-MX"]):
        if not native_issuer_origin(request):
            return JSONResponse({"reason": "issuer_required"}, status_code=403, headers=_PRIVATE)
        if not is_requester_run_id(run_id) or request.url.query:
            return JSONResponse({"reason": "unavailable"}, status_code=404, headers=_PRIVATE)
        if (request.method == "GET") != (operation == "inspect"):
            return JSONResponse({"reason": "method_not_allowed"}, status_code=405, headers=_PRIVATE)
        form = None
        if operation != "inspect":
            model = {"activate": _Activation, "revoke": _Revocation}.get(operation, _Issuance)
            form = await _read_form(request, model)
            if isinstance(form, JSONResponse):
                return form
        try:
            result = await run_in_threadpool(operate, request, run_id, operation, form)
        except PreparationInProgress:
            return JSONResponse({"reason": "preparation_in_progress"}, status_code=503, headers=_PRIVATE)
        except Exception:
            # Never expose private run contents or database/provider diagnostics.
            return JSONResponse({"reason": "issuance_unavailable"}, status_code=409, headers=_PRIVATE)
        return result if isinstance(result, Response) else JSONResponse(result, headers=_PRIVATE)

    return router
