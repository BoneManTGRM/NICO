"""Dormant FastAPI adapter. No app mounts it without explicit trusted services."""
from dataclasses import dataclass
import logging
from typing import Annotated, Callable, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .direct_return import CALLBACK, COOKIE, PROTOCOL, DirectReturn, backend_request
from .requester_privacy import admitted
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .oauth_callback import (
    ResumedIntake, begin_authorization, clear_binding_cookie, resume_intake,
)
from .oauth_state import GithubAppFlow, Pending
from .download_binding import DownloadUnavailable
from .pending_intake import PendingIntake, PendingRecovery
from .provider_download import VerifiedSession
from .requester_handoff import FreshSignInRequired, OrdinaryRequesterHandoff

_LOG = logging.getLogger(__name__)
_PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
_RECEIPT_COOKIE_NAME = "__Host-nico_requester_oauth"
_LIMIT = 4096
_PREFIX = "/requester/self-serve"


class IntakeForm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repository: Annotated[str, Field(min_length=1, max_length=160)]
    full_name: Annotated[str, Field(min_length=1, max_length=200)]
    permission_attested: bool
    terms_shown: Annotated[str, Field(min_length=1, max_length=64)]
    locale: Literal["en", "es-MX"] = "en"


class AcceptForm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    handoff_id: Annotated[str, Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")]
    terms_shown: Annotated[str, Field(min_length=1, max_length=64)]
    locale: Literal["en", "es-MX"]


class RecoveryForm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["accept", "resume", "progress", "download"]
    run_id: Annotated[str, Field(pattern=r"^comprun_5251[0-9a-f]{28}$", min_length=40, max_length=40)]
    locale: Literal["en", "es-MX"]
    handoff_id: Annotated[str, Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")] | None = None
    terms_shown: Annotated[str, Field(min_length=1, max_length=64)] | None = None


@dataclass(frozen=True)
class PrefillDependencies:
    browser_origin: str
    client_id: str
    flow: GithubAppFlow
    terms_revision: Callable[[], str]
    exchange: Callable[[str, Pending], VerifiedSession | None]
    # Must issue private, session-bound continuation via an app-owned response.
    # It must not authorize delivery or start a run.
    handoff: Callable[[ResumedIntake], Response]
    # The app-owned broker must verify a fresh requester session for this browser
    # and atomically consume the short-lived continuation tied to that session.
    # This router deliberately cannot derive one from request data.
    consume_prefill: Callable[[Request], PendingIntake | None] | None = None
    accept_new_intake: Callable[[], bool] | None = None
    direct: DirectReturn | None = None


def _error(status, reason):
    return JSONResponse({"reason": reason}, status_code=status, headers=_PRIVATE)


def _binding_values(request, cookie=_RECEIPT_COOKIE_NAME):
    matches = []
    for header in request.headers.getlist("cookie"):
        for item in header.split(";"):
            name, separator, value = item.strip().partition("=")
            if separator and name == cookie:
                matches.append(value)
    return matches


async def _read_form(request, model):
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
        return _error(415, "json_required")
    data = bytearray()
    async for piece in request.stream():
        if len(piece) > _LIMIT - len(data):
            return _error(413, "intake_too_large")
        data.extend(piece)
    try:
        return model.model_validate_json(bytes(data))
    except ValidationError:
        return _error(400, "invalid_intake")


def requester_prefill_router(
    deps: PrefillDependencies, *, ordinary: OrdinaryRequesterHandoff | None = None,
) -> APIRouter:
    origin = urlsplit(deps.browser_origin)
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.password is not None or origin.path or origin.fragment or origin.query
            or deps.browser_origin != f"https://{origin.netloc}"):
        raise ValueError("invalid configured requester origin")
    direct = deps.direct
    expected_callback = direct.callback if direct is not None else deps.browser_origin + _PREFIX + "/callback"
    if deps.flow.registered_callback != expected_callback:
        raise ValueError("configured requester callback does not match this route")
    router = APIRouter(prefix=_PREFIX)

    proxy = "/direct-v1" if direct is not None else ""

    def oauth_ready():
        # Keep existing private progress and report readback independent of new sign-ins.
        if direct is None or expected_callback == direct.backend + (
                "/internal/requester-pilot/self-serve/railway-callback"):
            return True
        if (direct.front == deps.browser_origin == "https://nico.front.test"
                and direct.backend == "https://nico.back.test"):
            return True
        return (direct.callback == direct.backend + CALLBACK == deps.flow.registered_callback
                and direct.front == deps.browser_origin
                and admitted(direct.front, direct.callback, deps.client_id, deps.terms_revision()))

    def transport_allowed(request):
        return direct is None or (backend_request(request, direct.backend)
                                  and request.headers.getlist("x-nico-requester-protocol") == [PROTOCOL]
                                  and not request.url.query)

    @router.post(proxy + "/sign-in", include_in_schema=False)
    async def start(request: Request):
        if not transport_allowed(request) or request.headers.getlist("origin") != [deps.browser_origin]:
            return _error(403, "origin_not_allowed")
        if deps.accept_new_intake is not None and not deps.accept_new_intake():
            return _error(503, "requester_retention_unavailable")
        if not oauth_ready():
            return _error(503, "sign_in_unavailable")
        form = await _read_form(request, IntakeForm)
        if isinstance(form, Response):
            return form
        terms = await run_in_threadpool(deps.terms_revision)
        if form.terms_shown != terms:
            return _error(409, "terms_changed")
        try:
            draft = PendingIntake(form.repository, form.full_name, form.permission_attested, terms, form.locale)
            if draft.permission_attested is not True:
                return _error(400, "attestation_required")
            if direct is None:
                start = await run_in_threadpool(begin_authorization, deps.flow, client_id=deps.client_id, intake=draft)
        except ValueError:
            return _error(400, "invalid_intake")
        if ordinary is not None:
            try:
                await run_in_threadpool(ordinary.rotate, request)
            except Exception:
                return _error(503, "handoff_unavailable")
        if direct is not None:
            try:
                return await run_in_threadpool(direct.prepare, draft)
            except Exception:
                return _error(503, "sign_in_unavailable")
        return JSONResponse({"authorization_url": start.location}, status_code=200,
                            headers={**_PRIVATE, "Set-Cookie": start.cookie})

    def finish(request, result):
        if isinstance(result.intake, PendingRecovery):
            if ordinary is None:
                return _error(404, "handoff_unavailable")
            try:
                ordinary.rotate(request)
                response = ordinary.finish_recovery(request, result, deps.terms_revision)
            except (PermissionError, DownloadUnavailable):
                response = _error(404, "requester_recovery_unavailable")
            except Exception:
                response = _error(503, "requester_recovery_unavailable")
        elif ordinary is None:
            response = deps.handoff(result)
        else:
            try:
                ordinary.rotate(request)
                response = ordinary.issue(result)
            except Exception:
                response = _error(503, "handoff_unavailable")
        for name, value in _PRIVATE.items():
            response.headers[name] = value
        return response

    if direct is None:
        @router.get("/callback", include_in_schema=False)
        def callback(request: Request):
            if deps.accept_new_intake is not None and not deps.accept_new_intake():
                return _error(503, "requester_retention_unavailable")
            result = resume_intake(
                deps.flow, codes=request.query_params.getlist("code"), states=request.query_params.getlist("state"),
                binding_cookies=_binding_values(request), exchange_verified=deps.exchange, current_terms=deps.terms_revision(),
            )
            if result is None:
                return _error(403, "sign_in_unavailable")
            response = finish(request, result)
            response.headers.append("Set-Cookie", clear_binding_cookie())
            return response
    else:
        def ready(request):
            return (backend_request(request, direct.backend) and oauth_ready()
                    and (deps.accept_new_intake is None or deps.accept_new_intake()))

        @router.post("/railway-start", include_in_schema=False)
        async def railway_start(request: Request):
            try:
                if (not ready(request) or request.url.query or request.headers.getlist("origin") != [deps.browser_origin]
                        or request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded"):
                    return _error(403, "invalid_launch")
                data = bytearray()
                async for part in request.stream():
                    if len(part) > 50 - len(data):
                        return _error(413, "invalid_launch")
                    data.extend(part)
                if not data.startswith(b"launch=") or len(data) != 50:
                    return _error(400, "invalid_launch")
                return await run_in_threadpool(direct.launch, data[7:].decode("ascii"), deps)
            except ClientDisconnect:
                return _error(403, "sign_in_unavailable")
            except Exception:
                _LOG.warning("nico_requester_railway_start_failed", exc_info=False)
                return _error(403, "sign_in_unavailable")

        @router.get("/railway-callback/", include_in_schema=False)
        def noncanonical_railway_callback():
            # Handle this path here rather than letting the router normalize it.
            return _error(404, "sign_in_unavailable")

        @router.get("/railway-callback", include_in_schema=False)
        def railway_callback(request: Request):
            try:
                if not ready(request):
                    return _error(503, "sign_in_unavailable")
                return direct.receive(request, _binding_values(request), deps)
            except Exception:
                _LOG.warning("nico_requester_railway_callback_failed", exc_info=False)
                return _error(403, "sign_in_unavailable")

        @router.post(proxy + "/complete", include_in_schema=False)
        def complete(request: Request):
            cookies = _binding_values(request, COOKIE)
            if (not ready(request) or not transport_allowed(request) or len(cookies) != 1
                    or request.headers.getlist("origin") != [deps.browser_origin]):
                return _error(403, "sign_in_unavailable")
            try:
                response = finish(request, direct.redeem(cookies[0], deps))
            except Exception:
                response = _error(403, "sign_in_unavailable")
            response.headers.append("Set-Cookie", f"{COOKIE}=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax")
            return response

    @router.get(proxy + "/prefill", include_in_schema=False)
    def prefill(request: Request):
        if not transport_allowed(request) or deps.consume_prefill is None:
            return _error(404, "prefill_unavailable")
        origins = request.headers.getlist("origin")
        fetch_sites = request.headers.getlist("sec-fetch-site")
        if ((origins and origins != [deps.browser_origin])
                or (fetch_sites and fetch_sites != ["same-origin"])):
            return _error(403, "origin_not_allowed")
        if request.url.query:
            return _error(400, "invalid_prefill")
        if ordinary is not None:
            try:
                payload = ordinary.restore(request, deps.terms_revision)
            except Exception:
                return _error(503, "handoff_unavailable")
            if payload is None:
                return Response(status_code=204, headers=_PRIVATE)
            return JSONResponse(payload, headers=_PRIVATE)
        draft = deps.consume_prefill(request)
        if draft is None:
            return Response(status_code=204, headers=_PRIVATE)
        if type(draft) is not PendingIntake:
            return _error(503, "prefill_unavailable")
        try:
            draft = draft.with_current_terms(deps.terms_revision())
        except ValueError:
            return _error(503, "prefill_unavailable")
        return JSONResponse({
            "repository": draft.repository,
            "full_name": draft.full_name,
            "permission_attested": draft.permission_attested,
            "terms_shown": draft.terms_shown,
            "locale": draft.locale,
        }, headers=_PRIVATE)

    if ordinary is not None:
        @router.post(proxy + "/recover", include_in_schema=False)
        async def recover(request: Request):
            if not transport_allowed(request) or request.headers.getlist("origin") != [deps.browser_origin]:
                return _error(403, "origin_not_allowed")
            if request.url.query:
                return _error(400, "invalid_recovery")
            if deps.accept_new_intake is not None and not deps.accept_new_intake():
                return _error(503, "requester_retention_unavailable")
            if not oauth_ready():
                return _error(503, "sign_in_unavailable")
            form = await _read_form(request, RecoveryForm)
            if isinstance(form, Response):
                return form
            if (form.action == "accept") != (form.handoff_id is not None and form.terms_shown is not None):
                return _error(400, "invalid_recovery")
            try:
                action = await run_in_threadpool(ordinary.recovery_action, request, form)
                if direct is not None:
                    return await run_in_threadpool(direct.prepare, action)
                start = await run_in_threadpool(begin_authorization, deps.flow, client_id=deps.client_id, intake=action)
            except ValueError:
                return _error(400, "invalid_recovery")
            except PermissionError:
                return _error(404, "requester_recovery_unavailable")
            except Exception:
                return _error(503, "requester_recovery_unavailable")
            return JSONResponse({"authorization_url": start.location}, headers={**_PRIVATE, "Set-Cookie": start.cookie})

        @router.post(proxy + "/accept", include_in_schema=False)
        async def accept(request: Request):
            if not transport_allowed(request) or request.headers.getlist("origin") != [deps.browser_origin]:
                return _error(403, "origin_not_allowed")
            if request.url.query:
                return _error(400, "invalid_intake")
            if deps.accept_new_intake is not None and not deps.accept_new_intake():
                return _error(503, "requester_retention_unavailable")
            form = await _read_form(request, AcceptForm)
            if isinstance(form, Response):
                return form
            try:
                run_id = await run_in_threadpool(ordinary.submit, request, form, deps.terms_revision)
            except FreshSignInRequired:
                return _error(401, "fresh_github_sign_in_required")
            except PermissionError:
                return _error(403, "requester_authority_required")
            except Exception:
                return _error(503, "ordinary_intake_unavailable")
            return JSONResponse({"run_id": run_id}, headers=_PRIVATE)

    return router
