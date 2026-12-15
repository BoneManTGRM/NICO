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
from .report_store import PreparationInProgress
from .pilot_receipt import require_fixture_mode
from .prefill_http import _read_form
from .run_identity import is_requester_run_id
from .sealed_readback import SealedPdf

_PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
_LANGUAGES = ("en", "es-MX")
_COVERAGE_MARKER = "verified_source_coverage_presentation_v1"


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


def _localized_coverage_anchor(localized, request, authority):
    from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRange, _validated_range

    composed = authority.composed_ranges.get(request.locale)
    finalized = authority.finalized_source_ranges.get(request.locale)
    if (type(composed) is not CoveragePageRange or type(finalized) is not CoveragePageRange
            or localized["json"].get("report_language") != request.locale
            or type(localized.get("pdf_page_count")) is not int):
        raise ValueError("ordinary_coverage_localized_result_missing")
    # The actual assembler return is the sole alternate source. If a final
    # locale wrapper moved pages after Phase17, re-check those returned bytes,
    # not a second renderer invocation or an intermediate package.
    if finalized.artifact_sha256 != localized.get("pdf_sha256"):
        from base64 import b64decode

        pdf = b64decode(localized["pdf_base64"], validate=True)
        if sha256(pdf).hexdigest() != localized.get("pdf_sha256"):
            raise ValueError("ordinary_coverage_localized_artifact_digest_mismatch")
        finalized = _validated_range(pdf, request, expected_count=localized["pdf_page_count"])
    if (composed.projection_sha256 != finalized.projection_sha256
            or not 2 <= finalized.first_page <= localized["pdf_page_count"]):
        raise ValueError("ordinary_coverage_localized_result_changed")
    return finalized


def _sealed_pair(record, payload, *, pilot=False, coverage_proof_out=None):
    source = record["identity"]["report_language"]
    if source not in _LANGUAGES:
        raise ValueError("invalid_report_language")
    expected = assert_expected_review_artifact_identity(record, payload["expected_artifact_identity"])
    other = "es-MX" if source == "en" else "en"
    package = report_package_from_record(record)
    source_id = _validate_status_canonical_identity(
        {**record["identity"], "reports": package}, package["json"],
    )["report_id"]
    from .ordinary_issuer_coverage_proof_v1 import protected_coverage
    coverage = protected_coverage(record)
    marked = coverage is not None
    scores = None
    if not pilot:
        # Reject a private draft before rendering or authorizing its sibling.
        # _assemble_target compares both ledgers. The store checks the actual
        # retained bytes against the protected revision before activation.
        from nico.ordinary_delivery_scores import delivery_scores
        scores = delivery_scores(record, package["json"], required=True)
    if marked:
        if pilot or type(coverage_proof_out) is not list or coverage_proof_out:
            raise ValueError("ordinary_coverage_private_prepare_required")
        from nico.generated_coverage_render_scope_v1 import generated_coverage_authority

        original = coverage.primary
        with generated_coverage_authority(coverage.request.generated_export) as authority:
            localized = _assemble_target(package["json"], other)
            alternate = _localized_coverage_anchor(localized, coverage.for_locale(other), authority)
    else:
        localized = _assemble_target(package["json"], other)
    # The locale renderer returns a package built from canonical JSON. Carry
    # the validated source report ID when the outer envelope omits that field.
    localized.setdefault("report_id", source_id)
    if localized["report_id"] != source_id:
        raise ValueError("localized_report_identity_mismatch")
    if not pilot:
        source_canonical, target_canonical = package["json"], localized["json"]
        if marked or _COVERAGE_MARKER in target_canonical:
            from nico.source_table_export_binding import _encoded

            if (not marked or _COVERAGE_MARKER not in source_canonical or _COVERAGE_MARKER not in target_canonical
                    or _encoded(source_canonical[_COVERAGE_MARKER]) != _encoded(target_canonical[_COVERAGE_MARKER])):
                raise ValueError("ordinary_coverage_localized_projection_mismatch")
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
        context, {**payload, "expected_artifact_identity": localized_identity},
    )
    pair = []
    for language, edition, identity in (
        (source, record, expected), (other, context, localized_identity),
    ):
        prepared = _prepare_automated_delivery_pdf(
            edition, expected_artifact_identity=identity, native_requester=True, pilot=pilot,
        )
        if marked and prepared.authorization.get("source_pdf_sha256") != (
            original.artifact_sha256 if language == source else alternate.artifact_sha256
        ):
            raise ValueError("ordinary_coverage_sealed_source_changed")
        content = prepared.pdf_bytes
        source_digest = identity["artifact_digests"]["pdf"]["sha256"]
        if (prepared.authorization["source_pdf_sha256"] != source_digest
                or prepared.authorization["source_report_artifact_digest"] != identity["report_artifact_digest"]
                or sha256(content).hexdigest() == source_digest):
            raise ValueError("requester_report_source_mismatch")
        # Match the printed source seal to the exact edition authorized by the
        # renderer, before retaining either private PDF.
        _verify_certificate(content, locale=language, run_id=record["identity"]["run_id"],
                            repository=record["identity"]["repository"],
                            commit_sha=record["identity"]["commit_sha"], pilot=pilot,
                            source_pdf_sha256=source_digest, scores=scores)
        pair.append(RetainedEdition(language, SealedPdf(sha256(content).hexdigest(), len(content)),
                                    content, source_digest))
    if pair[0].binding.sha256_hex == pair[1].binding.sha256_hex:
        raise ValueError("requester_report_editions_not_distinct")
    retained = tuple(pair)
    if marked:
        from .ordinary_issuer_coverage_proof_v1 import build_ordinary_prepared_coverage_proof
        coverage_proof_out.append(build_ordinary_prepared_coverage_proof(record, coverage, alternate, retained))
    return retained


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

        def authorize():
            return bound_native_policy(request, policy)

        if not authorize():
            raise DownloadUnavailable()
        if operation == "revoke":
            if not store.revoke_pair(run_id=run_id, revision=form.revision, policy=policy, authorize=authorize):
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
        assert_expected_review_artifact_identity(record, form.expected_artifact_identity)
        ordinary.require_automated_delivery_authorization(record, payload)
        from .ordinary_issuer_coverage_proof_v1 import ordinary_coverage_proof_required
        marked = ordinary_coverage_proof_required(record)
        if marked and pilot:
            raise DownloadUnavailable()
        if operation.startswith("read-"):
            locale = operation.removeprefix("read-")
            if locale not in _LANGUAGES:
                raise DownloadUnavailable()
            edition = store.read_prepared(record=record, recipient=recipient, policy=policy,
                                          locale=locale, authorize=authorize)
            return Response(edition.content, media_type="application/pdf",
                            headers={**_PRIVATE, "Content-Language": locale, "X-Content-Type-Options": "nosniff"})
        if operation == "activate":
            if set(form.editions) != set(_LANGUAGES):
                raise DownloadUnavailable()
            expected = {lang: SealedPdf(seal.sha256, seal.size) for lang, seal in form.editions.items()}
            store.activate_pair(record=record, recipient=recipient, expected=expected, policy=policy,
                                authorize=authorize)
            return {"state": "active", "human_reviewed": False}

        def render():
            if not authorize():
                raise DownloadUnavailable()
            coverage_proof = []
            private_prepare = {"coverage_proof_out": coverage_proof} if marked else {}
            editions = _sealed_pair(record, payload, pilot=pilot, **private_prepare)
            if not authorize() or (marked and len(coverage_proof) != 1):
                raise DownloadUnavailable()
            return editions, coverage_proof[0] if marked else None

        seals = store.prepare_pair(record=record, recipient=recipient, render=render,
                                   policy=policy, authorize=authorize)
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
