"""Prepare and activate recipient-bound NICO report editions under scoped issuer authority."""
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from nico import comprehensive_api_routes as ordinary
from nico.bilingual_coverage_pdf_proof import verify_printed_coverage_pair
from nico.comprehensive_score_assurance_ledger_v45 import assurance_headline, source_security_assurance
from nico.complete_assessment_gate_v1 import require_retained_assessment
from nico.comprehensive_scanner_inventory_v1 import verify_status_scanner_evidence
from nico.comprehensive_automated_delivery_v1 import _prepare_automated_delivery_pdf
from nico.comprehensive_localized_edition_v1 import _context
from nico.comprehensive_review_decision_v1 import (
    assert_expected_review_artifact_identity, report_package_from_record, review_artifact_identity,
)
from nico.comprehensive_same_run_locale_report_v1 import _assemble_target, _validate_status_canonical_identity
from nico.retained_section_measurements_v1 import require_requester_measurement_claims

from .analyzer_evidence import analyzers_allow_issuance
from .bilingual_seal import RetainedEdition
from .download_binding import DownloadUnavailable, Principal
from .issuer_policy import IssuerPolicy, bound_native_policy, current_native_policy, native_issuer_origin
from .issuer_worker import _expected_cover_facts, _verify_certificate, _verify_printed_cover
from .pilot_receipt import require_fixture_mode
from .prefill_http import _read_form
from .report_evidence import original_report_evidence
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


def _sealed_pair(record, payload, *, pilot=False, reservation=None):
    source = record["identity"]["report_language"]
    if source not in _LANGUAGES:
        raise ValueError("invalid_report_language")
    expected = assert_expected_review_artifact_identity(record, payload["expected_artifact_identity"])
    other = "es-MX" if source == "en" else "en"
    package = report_package_from_record(record)
    source_id = _validate_status_canonical_identity(
        {**record["identity"], "reports": package}, package["json"],
    )["report_id"]
    original = None if pilot else original_report_evidence(record)
    pair = []
    for language in (source, other):
        if pilot and language == source:
            edition, identity = record, expected
        else:
            # Both customer editions use the current renderer. Even a correctly
            # hashed historical PDF can contain obsolete presentation-only claims.
            if pilot:
                # A private test receipt has no assessed repository. Localize the
                # same inert fixture, not a customer report via a full assessment
                # rebuild (which adds report registers absent from the fixture).
                from scripts.requester_pilot import _fixture_package
                require_fixture_mode(record, package["json"], pilot=True)
                fixture_identity = {**record["identity"], "report_language": language}
                if "locale" in fixture_identity:
                    fixture_identity["locale"] = language
                localized = _fixture_package(fixture_identity, record["created_at"])
            else:
                localized = _assemble_target(package["json"], language)
            localized.setdefault("report_id", source_id)
            if localized["report_id"] != source_id:
                raise ValueError("localized_report_identity_mismatch")
            edition = _context(record, {
                "report_language": language, "report_package": localized,
                "state": {key: record[key] for key in (
                    "revision", "status", "terminal", "human_review_required", "human_review_completed",
                    "client_delivery_allowed", "updated_at", "review_history",
                ) if key in record},
            })
            if not pilot and not analyzers_allow_issuance(edition, localized["json"], reservation):
                raise DownloadUnavailable()
            ordinary.require_automated_delivery_authorization(edition, payload)
            identity = review_artifact_identity(edition)
        prepared = _prepare_automated_delivery_pdf(
            edition, expected_artifact_identity=identity, native_requester=True, pilot=pilot, original_evidence=original,
        )
        authorization = prepared.authorization
        if authorization["report_language"] != language:
            raise ValueError("requester_edition_language_mismatch")
        seal = SealedPdf(authorization["final_pdf_sha256"], authorization["final_pdf_size_bytes"])
        pair.append(RetainedEdition(language, seal, prepared.pdf_bytes, None if pilot else localized["pdf_sha256"]))
    if not pilot:
        evidence = {**original, "edition_body_sha256": {ed.locale: ed.source_pdf_sha256 for ed in pair}}
        for ed in pair:
            _verify_certificate(ed.content, locale=ed.locale, run_id=record["identity"]["run_id"],
                                repository=record["identity"]["repository"], commit_sha=record["identity"]["commit_sha"],
                                evidence=evidence)
    return tuple(pair)


def _verify_activation_covers(record, expected, editions):
    if len(editions) != 2 or {e.locale: e.binding for e in editions} != expected:
        raise DownloadUnavailable()
    canonical = report_package_from_record(record)["json"]
    assessment = canonical.get("assessment")
    # Rebuild the headline from the bound stage profiles, independently of the
    # cached headline/metrics and the PDF text being checked. Do this once per pair.
    assurance = source_security_assurance(canonical)
    identity = record["identity"]
    for edition in editions:
        facts = _expected_cover_facts(
            assessment, locale=edition.locale, repository=identity["repository"], commit_sha=identity["commit_sha"],
        )
        spanish = edition.locale == "es-MX"
        facts[42, 507] = "Postura ejecutiva" if spanish else "Executive posture"
        headline = assurance_headline({"source_security_assurance": assurance}, spanish=spanish)
        _verify_printed_cover(edition.content, facts, expected_headline=headline)
    # Verify the original assessment against the same sealed bytes whose
    # identity and requester standing are rechecked at activation.
    verify_printed_coverage_pair(
        record["stage_results"], identity,
        {edition.locale: edition.content for edition in editions},
        {locale: seal.sha256_hex for locale, seal in expected.items()},
        allow_not_applicable=True, canonical_stages=canonical.get("stage_summaries"),
    )


def requester_issuance_router(store, *, automatic=False, pilot=False, authorize_requester=None) -> APIRouter:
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
        if (reservation.get("status") != "accepted" or type(actor) is not int or actor <= 0
                or binding.get("pilot", False) is not pilot):
            raise DownloadUnavailable()
        record = service.load_read_only(run_id)
        if record["identity"]["run_id"] != run_id or record["identity"]["commit_sha"] != binding["source_commit"]:
            raise DownloadUnavailable()
        package = report_package_from_record(record)
        require_fixture_mode(record, package.get("json"), pilot=pilot)
        if not pilot:
            require_requester_measurement_claims(package["json"])
        return record, actor, reservation

    def operate(request, run_id, operation, form):
        policy = form.policy_scope if isinstance(form, _Issuance) else current_native_policy()
        if not bound_native_policy(request, policy):
            raise DownloadUnavailable()
        if operation == "revoke":
            if not store.revoke_pair(run_id=run_id, revision=form.revision, policy=policy,
                                     authorize=lambda: bound_native_policy(request, policy)):
                raise DownloadUnavailable()
            return {"state": "revoked"}
        record, actor, reservation = source(request, run_id)
        if actor != policy.recipient_actor_id:
            raise DownloadUnavailable()
        recipient = Principal("https://github.com", str(actor))
        if operation == "inspect":
            if not policy.matches(store.bound_run(run_id, recipient)):
                raise DownloadUnavailable()
            return {"recipient_actor_id": actor, "expected_artifact_identity": review_artifact_identity(record),
                    **({} if pilot else {"report_evidence": original_report_evidence(record)}),
                    "repository": record["identity"]["repository"], "commit_sha": record["identity"]["commit_sha"]}
        if actor != form.recipient_actor_id:
            raise DownloadUnavailable()

        def standing_current():
            return (callable(authorize_requester) and authorize_requester(run_id, actor) is True
                    and bound_native_policy(request, form.policy_scope))

        # Do not load or parse retained editions for activation without
        # current standing. The later check inside activation is still required.
        if not standing_current():
            raise DownloadUnavailable()
        payload = form.model_dump()
        assert_expected_review_artifact_identity(record, form.expected_artifact_identity)
        canonical = report_package_from_record(record)["json"]

        def evidence_current():
            return pilot or analyzers_allow_issuance(record, canonical, reservation)

        if not evidence_current():
            raise DownloadUnavailable()
        ordinary.require_automated_delivery_authorization(record, payload)
        if not pilot:
            # Derive status and canonical evidence from the very record being issued.
            # Fresh verification reads retained scanner bytes, not requester claims.
            status = ordinary._controller(request)._response(record, operation="status", browser_projection=True)
            verified = verify_status_scanner_evidence(status)
            require_retained_assessment(
                report_package_from_record(record)["json"], verified,
                expected_commit=record["identity"]["commit_sha"], expected_run=run_id,
            )
        if operation.startswith("read-"):
            locale = operation.removeprefix("read-")
            if locale not in _LANGUAGES:
                raise DownloadUnavailable()
            edition = store.read_prepared(record=record, recipient=recipient, policy=form.policy_scope, locale=locale)
            if not evidence_current() or not standing_current():
                raise DownloadUnavailable()
            return Response(edition.content, media_type="application/pdf",
                            headers={**_PRIVATE, "Content-Language": locale, "X-Content-Type-Options": "nosniff"})
        if operation == "activate":
            if set(form.editions) != set(_LANGUAGES):
                raise DownloadUnavailable()
            expected = {lang: SealedPdf(seal.sha256, seal.size) for lang, seal in form.editions.items()}
            if not pilot:
                # This also checks previously prepared bytes. Parse outside the
                # read transaction; activate_pair rechecks the same seals.
                _verify_activation_covers(
                    record, expected, store.prepared_pair(record=record, recipient=recipient, policy=form.policy_scope)
                )
            store.activate_pair(record=record, recipient=recipient, expected=expected, policy=form.policy_scope,
                                authorize=lambda: evidence_current() and standing_current())
            return {"state": "active", "human_reviewed": False}
        previous = store.prepared_pair(record=record, recipient=recipient, policy=form.policy_scope)
        if previous:
            # Retained-byte verification may take time. Do not return reusable
            # seals if requester permission or original evidence was lost.
            if not evidence_current() or not standing_current():
                raise DownloadUnavailable()
            editions = previous
        else:
            editions = _sealed_pair(record, payload, pilot=pilot, reservation=reservation)
            editions = store.prepare_pair(record=record, recipient=recipient, editions=editions, policy=form.policy_scope,
                                          authorize=lambda: evidence_current() and standing_current(), return_editions=True)
        seals = {ed.locale: {"sha256": ed.binding.sha256_hex, "size": ed.binding.size} for ed in editions}
        result = {"editions": seals, "human_reviewed": False}
        if not pilot:
            result["edition_body_sha256"] = {ed.locale: ed.source_pdf_sha256 for ed in editions}
        return result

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
        except Exception:
            # Never expose private run contents or database/provider diagnostics.
            return JSONResponse({"reason": "issuance_unavailable"}, status_code=409, headers=_PRIVATE)
        return result if isinstance(result, Response) else JSONResponse(result, headers=_PRIVATE)

    return router
