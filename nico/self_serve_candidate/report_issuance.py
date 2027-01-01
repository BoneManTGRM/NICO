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
from .issuer_worker import _verify_certificate
from .issuer_policy import IssuerPolicy, bound_native_policy, current_native_policy, native_issuer_origin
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


def _sealed_pair(record, payload, *, pilot=False, verified_scores=None):
    source = record["identity"]["report_language"]
    if source not in _LANGUAGES:
        raise ValueError("invalid_report_language")
    expected = assert_expected_review_artifact_identity(record, payload["expected_artifact_identity"])
    other = "es-MX" if source == "en" else "en"
    package = report_package_from_record(record)
    source_id = _validate_status_canonical_identity(
        {**record["identity"], "reports": package}, package["json"],
    )["report_id"]
    localized = _assemble_target(package["json"], other)
    if verified_scores is not None:
        from nico.ordinary_score_policy import _seven
        if _seven(localized["json"]["assessment"]) != verified_scores:
            raise DownloadUnavailable()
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
        context, {**payload, "expected_artifact_identity": localized_identity},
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
        printed = _verify_certificate(
            content, locale=language, run_id=record["identity"]["run_id"], pilot=pilot,
            repository=record["identity"]["repository"], commit_sha=record["identity"]["commit_sha"],
            require_disclosure=verified_scores is not None,
        )
        if (printed != source_digest or prepared.authorization["source_pdf_sha256"] != source_digest
                or prepared.authorization["source_report_artifact_digest"] != identity["report_artifact_digest"]):
            raise ValueError("requester_report_source_mismatch")
        pair.append(RetainedEdition(language, SealedPdf(sha256(content).hexdigest(), len(content)),
                                    content, source_pdf_sha256=source_digest))
    return tuple(pair)


def _verify_automatic_report(record, store):
    """Reconcile the exact sealed source with retained scanner bytes, without a browser assertion."""
    from nico.complete_assessment_gate_v1 import require_retained_assessment, scanner_execution_summary
    from nico.comprehensive_scanner_inventory_v1 import scanner_evidence_binding, verify_status_scanner_evidence

    identity = record["identity"]
    canonical = report_package_from_record(record)["json"]
    expected = {"expected_commit": identity["commit_sha"], "expected_run": identity["run_id"]}
    projection = {
        **{key: identity[key] for key in ("run_id", "customer_id", "project_id", "repository", "commit_sha")},
        "terminal": record["terminal"], "revision": record["revision"],
        "scanner_execution_summary": scanner_execution_summary(canonical, **expected),
        "scanner_evidence_binding": scanner_evidence_binding(record, canonical),
    }
    status = verify_status_scanner_evidence(projection)
    require_retained_assessment(canonical, status, **expected)
    from nico.ordinary_score_policy import verify_issue
    try:
        return verify_issue(record, canonical, store)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise DownloadUnavailable() from None


def requester_issuance_router(store, *, automatic=False, pilot=False) -> APIRouter:
    router = APIRouter(prefix="/internal/requester-reports", include_in_schema=False)

    if not automatic or store.pilot != pilot:
        return router

    def source(request, run_id, policy):
        if not is_requester_run_id(run_id):
            raise DownloadUnavailable()
        service = ordinary._service(ordinary._controller(request))
        reservation = service.load_public_intake(run_id) or {}
        binding = reservation.get("payload", {}).get("requester_binding", {})
        if (policy.from_installation != (binding.get("automatic_report") is True)
                or (policy.from_installation and pilot)):
            raise DownloadUnavailable()
        actor = binding.get("actor_id")
        if reservation.get("status") != "accepted" or type(actor) is not int or actor <= 0:
            raise DownloadUnavailable()
        # Inspection and sealed reads must never initialize missing review history.
        record = service.load_capture_diagnostics_record(run_id)
        if record["identity"]["run_id"] != run_id or record["identity"]["commit_sha"] != binding["source_commit"]:
            raise DownloadUnavailable()
        package = report_package_from_record(record)
        require_fixture_mode(record, package.get("json"), pilot=pilot)
        return record, actor

    def operate(request, run_id, operation, form):
        from . import receiver_runtime as rx
        fresh = rx._G_PROFILE is not None
        if fresh and (operation not in ("prepare", "activate") or pilot or
                      getattr(request.app.state, "requester_ipc_epoch", None) is None):
            raise DownloadUnavailable()
        policy = form.policy_scope if isinstance(form, _Issuance) else current_native_policy()
        if not bound_native_policy(request, policy):
            raise DownloadUnavailable()
        if operation == "revoke":
            if not store.revoke_pair(run_id=run_id, revision=form.revision, policy=policy,
                                     authorize=lambda: bound_native_policy(request, policy)):
                raise DownloadUnavailable()
            return {"state": "revoked"}
        record, actor = source(request, run_id, policy)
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
        ordinary.require_automated_delivery_authorization(record, payload)
        verified_scores = None
        score_pin = None
        # V1/V2 narrow delegation, not the retained evidence requirement.
        if not pilot and operation in ("prepare", "activate"):
            from nico.source_acquisition_truth import _digest
            from nico.source_function_witness_v1 import STORE_STATE_KEY
            verified_scores = _verify_automatic_report(record, getattr(request.app.state, STORE_STATE_KEY, None))
            score_pin = _digest(["nico.prepared-seven.v1", run_id, record["revision"],
                                 record["integrity_sha256"], verified_scores])
        epoch = getattr(request.app.state, "requester_ipc_epoch", None)
        if epoch is not None and operation in ("prepare", "activate"):
            # Only the native issuer reaches here, after the original policy,
            # recipient, artifact, scanner and seven-score checks. No browser
            # operation can name a pair, provide seals or confirm an approval.
            from secrets import token_hex
            from .requester_core import observe
            from .requester_wire import digest, encode, need
            need(not pilot and score_pin and actor == policy.recipient_actor_id)
            nonce = token_hex(32)
            subject = dict(nonce=nonce, run=run_id, revision=record["revision"],
                           commit=record["identity"]["commit_sha"], locales=["en","es-MX"],
                           scores=score_pin, form=form.model_dump(mode="json"))
            subject_hash = digest(encode(subject))
            if not fresh:
                observe(epoch, nonce, operation + "_pair", subject_hash)

        def mutate(fn):
            if not fresh:
                return fn()
            from .ipc_authority import transact_pair
            from .generation_reports import GenerationStore
            if type(store) is not GenerationStore:
                raise DownloadUnavailable()
            return transact_pair(epoch, nonce, operation + "_pair", subject_hash, fn)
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
            pair = store.prepared_pair(record=record, recipient=recipient, policy=form.policy_scope)
            if {item.locale: item.binding for item in pair} != expected:
                raise DownloadUnavailable()
            sources = {
                item.locale: _verify_certificate(
                    item.content, locale=item.locale, run_id=run_id, pilot=pilot,
                    repository=record["identity"]["repository"], commit_sha=record["identity"]["commit_sha"],
                    require_disclosure=verified_scores is not None,
                ) for item in pair
            }
            if (sources[record["identity"]["report_language"]] != identity["artifact_digests"]["pdf"]["sha256"]
                    or sources["en"] == sources["es-MX"]):
                raise DownloadUnavailable()
            mutate(lambda: store.activate_pair(record=record, recipient=recipient, expected=expected, policy=form.policy_scope,
                                printed_sources=sources, score_pin=score_pin,
                                authorize=lambda: bound_native_policy(request, form.policy_scope)))
            return {"state": "active", "human_reviewed": False}

        def render():
            if not bound_native_policy(request, form.policy_scope):
                raise DownloadUnavailable()
            pair = _sealed_pair(record, payload, pilot=pilot, verified_scores=verified_scores)
            if not bound_native_policy(request, form.policy_scope):
                raise DownloadUnavailable()
            return pair

        seals = mutate(lambda: store.prepare_pair(record=record, recipient=recipient, render=render,
                                   policy=form.policy_scope, score_pin=score_pin))
        return {"editions": seals, "human_reviewed": False}

    @router.post("/candidates")
    async def candidates(request: Request):
        from . import receiver_runtime as rx
        if rx._G_PROFILE is not None:
            return JSONResponse({"reason": "issuer_required"}, status_code=403, headers=_PRIVATE)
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
