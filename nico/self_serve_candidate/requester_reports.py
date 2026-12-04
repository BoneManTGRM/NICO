"""Private requester progress and download transport. Neither endpoint can issue an edition."""
from functools import partial
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from nico import comprehensive_api_routes as ordinary_routes
from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES

from .analyzer_evidence import analyzers_allow_issuance
from .direct_return import PROTOCOL, backend_request
from .download_binding import DownloadUnavailable, Edition, Principal, private_download
from .github_standing_client import check_requester
from .issuer_policy import pinned_request_scope
from .ordinary_intake import RequesterContinuation
from .prefill_http import _PRIVATE, _error, _read_form
from .provider_download import VerifiedSession
from .report_store import RequesterReportStore


def _native_gap(canonical, identity):
    from nico.assessment_cpp_configure_first_contract import PROFILE
    from nico.configure_first_report import configure_first_report_evidence
    from nico.native_build_report_status import _bound_build, _observed_build, _replay_outcomes_valid, retained_baseline_is_bound

    bound_identity = canonical.get("identity")
    if not isinstance(bound_identity, dict) or any(
            bound_identity.get(key) != identity.get(key) for key in ("run_id", "repository", "commit_sha")):
        return "native_checks_unverified"
    rows = [row for row in canonical.get("scanner_execution_records") or []
            if isinstance(row, dict) and isinstance(row.get("cpp_build_evidence"), dict)
            and row["cpp_build_evidence"].get("profile") and _bound_build(canonical, row, allow_baseline_only=True)]
    if len(rows) != 1 or not _observed_build(rows[0]):
        return "native_build_unverified"
    if rows[0]["cpp_build_evidence"].get("profile") != PROFILE:
        return "native_profile_unsupported"
    baseline = rows[0]["cpp_build_evidence"].get("baseline_native_evidence") or {}
    if (retained_baseline_is_bound(rows[0]) and baseline.get("native_exit_code") == 8
            and baseline.get("tests_passed") is False and isinstance(baseline.get("failed"), list) and baseline["failed"]):
        return "native_baseline_failed"
    _, _, verified = configure_first_report_evidence(rows[0], False, _replay_outcomes_valid)
    if not verified:
        return "native_replays_unverified"
    if "address" not in verified:
        return "native_asan_replay_unverified"
    if "undefined" not in verified:
        return "native_ubsan_replay_unverified"
    return "native_checks_unverified"


def _native_delivery_notice(service, run, source):
    """Check the current evidence behind the exact revision visible to the requester."""
    from nico.native_automated_issuance import _native_inputs, native_evidence_allows_issuance

    # Browser progress projections omit the retained stages needed for delivery.
    if "stage_results" not in source:
        source = service.load_read_only(run.run_id)
    retained_identity = source.get("identity")
    if (source.get("revision") != run.revision or source.get("integrity_sha256") != run.integrity
            or not isinstance(retained_identity, dict)
            or retained_identity.get("repository") != run.repository
            or retained_identity.get("run_id") != run.run_id
            or retained_identity.get("commit_sha") != run.commit):
        raise DownloadUnavailable()
    stage = source["stage_results"].get("final_comprehensive_report_generation", {})
    package = stage.get("report_package") or stage.get("reports") or {}
    canonical = package.get("json") if isinstance(package, dict) else None
    identity = canonical.get("identity") if isinstance(canonical, dict) else None
    if (not isinstance(identity, dict) or identity.get("run_id") != run.run_id
            or identity.get("commit_sha") != run.commit or identity.get("repository") != run.repository):
        return {"delivery_notice": "native_scope_unverified"}
    if not native_evidence_allows_issuance(source, canonical):
        if not _native_inputs(source["stage_results"], canonical, source["identity"]["commit_sha"]):
            return {"delivery_notice": "native_scope_unverified"}
        return {"delivery_notice": _native_gap(canonical, source["identity"])}
    if not analyzers_allow_issuance(source, canonical, native_verified=True):
        return {"delivery_notice": "analyzer_evidence_unverified"}
    return {}


class _RunForm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: Annotated[str, Field(min_length=40, max_length=40, pattern=r"^comprun_5251[0-9a-f]{28}$")]


class _PdfForm(_RunForm):
    locale: Literal["en", "es-MX"]


class RequesterReports:
    def __init__(self, store, *, client_factory, delivery_ready=True, pilot_scope=None, pinned_scope=None):
        self.store = store
        self._client = client_factory
        self.delivery_ready = delivery_ready
        self._pinned_scope = pilot_scope or pinned_scope

    def authorized_run(self, run_id, session):
        if type(session) is not VerifiedSession:
            raise PermissionError()
        principal = Principal("https://github.com", str(session.actor_id))
        run = self.store.bound_run(run_id, principal)
        with self._client() as client:
            current = check_requester(client, user_token=session.token, actor_id=session.actor_id,
                                      app_id=run.scope.app_id, installation_id=run.scope.installation_id,
                                      repository_id=run.scope.repository_id)
        if current is None or (self._pinned_scope is not None and not self._pinned_scope.allows_pinned_request(
                session.actor_id, current, run.commit)):
            raise DownloadUnavailable()
        return run

    def authorized_resume(self, request, run_id, session):
        self.authorized_run(run_id, session)

    def can_continue(self, run_id, *, current_session, expected=None):
        try:
            # The dispatcher calls this after it holds the run lock. Revalidate
            # the in-memory GitHub session for a commissioned request at that point.
            if expected is None or self._pinned_scope is not None:
                if current_session is None:
                    return False
                session = current_session(run_id)
                current = self.authorized_run(run_id, session)
                if current_session(run_id) != session:
                    return False
            else:
                current = self.store.bound_run(run_id, expected.principal)
        except (PermissionError, DownloadUnavailable):
            return False
        return ((expected is None or current == expected)
                and not current.terminal and current.status in ("ready", "running"))

    def _progress(self, request, run, current_session):
        controller = ordinary_routes._controller(request)
        service = ordinary_routes._service(controller)
        try:
            source = service.load_browser_projection(run.run_id)
        except ValueError:
            # An old derived projection may remain after another worker saved
            # the run. The independent canonical read still validates integrity.
            source = None
        if not source or source.get("revision") != run.revision or source.get("integrity_sha256") != run.integrity:
            source = service.load_read_only(run.run_id)
        if source.get("revision") != run.revision or source.get("integrity_sha256") != run.integrity:
            raise ValueError("requester_progress_changed")
        completed = source.get("completed_stages")
        if not isinstance(completed, list) or tuple(completed) != COMPREHENSIVE_STAGES[:len(completed)]:
            raise ValueError("invalid_requester_progress")
        if run.terminal:
            status = "completed" if run.status == "review_required" else "blocked" if run.status == "blocked" else "failed"
        elif run.status in ("ready", "running"):
            status = "queued" if run.status == "ready" else "running"
            guard = partial(self.can_continue, current_session=current_session, expected=run)
            guarded = RequesterContinuation(controller, guard, record_pinned_start=self._pinned_scope is not None)
            ordinary_routes.dispatch_browser_continuation(guarded, run_id=run.run_id, payload={})
        else:
            status = "blocked"
        locales = self.store.available_locales(run) if self.delivery_ready else []
        notice = {}
        if status == "completed" and self.delivery_ready and not self.store.pilot:
            notice = _native_delivery_notice(service, run, source)
            if notice:
                locales = []
        return JSONResponse({"run_id": run.run_id, "status": status,
                             "completed_stages": len(completed), "total_stages": len(COMPREHENSIVE_STAGES),
                             "available_locales": locales, **notice},
                            headers=_PRIVATE)

    def read(self, request, *, run_id, locale, action, session, current_session=None):
        run = self.authorized_run(run_id, session)
        if current_session is not None and current_session(run_id) != session:
            raise PermissionError()
        if action == "download":
            if not self.delivery_ready:
                return _error(503, "requester_report_storage_unavailable")
            value = private_download(run.principal, Edition(run_id, locale),
                                     store=self.store.for_authorized_run(run))
            if not self.store.pilot:
                service = ordinary_routes._service(ordinary_routes._controller(request))
                if _native_delivery_notice(service, run, {}):
                    raise DownloadUnavailable()
            # The PDF is only buffered. Withhold it if standing or the grant
            # changed while loading bytes and rechecking the retained evidence.
            if (self.authorized_run(run_id, session) != run
                    or locale not in self.store.available_locales(run)):
                raise DownloadUnavailable()
            response = Response(value.content, headers={**_PRIVATE, **value.headers})
        elif action == "progress":
            response = self._progress(request, run, current_session)
        else:
            raise DownloadUnavailable()
        if self._pinned_scope is not None and not self._pinned_scope.allows_pinned_request(
                run.actor_id, run.scope, run.commit):
            raise DownloadUnavailable()
        if current_session is not None and current_session(run_id) != session:
            raise PermissionError()
        return response

    def router(self, ordinary, *, browser_origin, direct=None):
        router = APIRouter(prefix="/requester/self-serve/direct-v1" if direct else "/requester/self-serve")

        async def handle(request, action, model):
            from .requester_handoff import FreshSignInRequired

            if direct and (not backend_request(request, direct.backend)
                           or request.headers.getlist("x-nico-requester-protocol") != [PROTOCOL]):
                return _error(403, "invalid_transport")
            if request.headers.getlist("origin") != [browser_origin] or request.url.query:
                return _error(403, "origin_not_allowed")
            sites = request.headers.getlist("sec-fetch-site")
            if sites and sites != ["same-origin"]:
                return _error(403, "origin_not_allowed")
            form = await _read_form(request, model)
            if isinstance(form, Response):
                return form

            def process():
                current_session = ordinary.session_reader(request)
                session = current_session(form.run_id)
                return self.read(request, run_id=form.run_id, locale=getattr(form, "locale", None),
                                 action=action, session=session, current_session=current_session)
            try:
                return await run_in_threadpool(process)
            except FreshSignInRequired:
                return _error(401, "requester_sign_in_required")
            except (PermissionError, DownloadUnavailable):
                return _error(404, "report_unavailable")
            except Exception:
                return _error(503, "requester_read_unavailable")

        @router.post("/progress", include_in_schema=False)
        async def progress(request: Request):
            return await handle(request, "progress", _RunForm)

        @router.post("/download", include_in_schema=False)
        async def download(request: Request):
            return await handle(request, "download", _PdfForm)

        return router


def configured_reports(app, connect, *, pilot_scope=None):
    store = RequesterReportStore(connect, dialect="postgres", pilot=pilot_scope is not None)
    store.verify_run_schema()
    try:
        store.verify_schema()
    except Exception:
        # An accepted run can be recovered before optional report storage is
        # provisioned. The issuer and all PDF reads still require that schema.
        delivery_ready = False
    else:
        delivery_ready = True
    return RequesterReports(store, client_factory=partial(httpx.Client, trust_env=False),
                            delivery_ready=delivery_ready, pilot_scope=pilot_scope, pinned_scope=pinned_request_scope(app))
