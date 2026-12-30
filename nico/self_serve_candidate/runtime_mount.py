"""Opt-in registration of requester form recovery on the existing NICO API."""
from asyncio import CancelledError, Event, create_task, wait_for
from contextlib import asynccontextmanager, closing, suppress
from datetime import datetime, timezone
from functools import partial
import hmac
import os
import re
from time import monotonic, time
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .direct_return import CALLBACK, DirectReturn, approved_origins
from .github_oauth_exchange import exchange_github_actor
from .github_target import resolve_target
from .issuer_policy import current_native_policy, pinned_request_scope
from .oauth_state import GithubAppFlow
from .oauth_state_store import SqlOAuthStateStore
from .prefill_browser_receipt import PrefillBrowserReceipts
from .prefill_http import PrefillDependencies
from .prefill_session import compose_requester_prefill
from .prefill_store import SqlRequesterPrefill
from .requester_handoff import OrdinaryRequesterHandoff

_ISSUER_INTERVAL_SECONDS = 60
_TERMS = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_CLIENT_ID = re.compile(r"[A-Za-z0-9_]{5,128}")
_QUERY_STATE = (
    "SELECT state_hash, browser_hash, redirect_uri, expires_at, verifier, intake_json "
    "FROM nico_self_serve_oauth_pending LIMIT 0"
)
_QUERY_PREFILL = (
    "SELECT session_hash, actor_id, expires_at, intake_json "
    "FROM nico_self_serve_requester_prefill LIMIT 0"
)


def _configured_factory(app):
    controller = getattr(app.state, "comprehensive_api_controller", None)
    store = getattr(getattr(controller, "_service", None), "_store", None)
    if getattr(app.state, "requester_pilot_scope", None) is not None:
        from scripts.requester_pilot import InertPilotController, _IsolatedPilotDatabase
        if (type(controller) is not InertPilotController or getattr(store, "_dialect", None) != "postgres"
                or type(store._connection_factory) is not _IsolatedPilotDatabase):
            raise ValueError("isolated_requester_pilot_required")
        return store._connection_factory
    state = getattr(app.state, "comprehensive_runtime", {})
    if (getattr(store, "_dialect", None) != "postgres"
            or state.get("persistence_adapter") != "postgres"
            or state.get("survives_container_replacement_verified") is not True):
        raise ValueError("requester_prefill_requires_existing_verified_postgres")
    return store._connection_factory


def _signin_factory(app, *, pilot, admission):
    from nico.postgres_schema_authority import preprovisioned_postgres
    from .signin_authority import storage_factory, _MODE

    if admission is not None:
        # Mandatory dedicated origin. No catch-and-retry on the core factory.
        return storage_factory(admission)
    if (preprovisioned_postgres() or _MODE in os.environ
            or getattr(app.state, "requester_production_mount", False)):
        raise RuntimeError("isolated_sign_in_required")
    # Only the existing inert pilot and embedded local harness reach this point.
    # Never permit the regular PostgreSQL connection as a legacy fallback.
    local = _configured_factory(app)
    if pilot:
        return local

    def embedded():
        from sqlite3 import Connection
        conn = local()
        if not isinstance(conn, Connection):
            conn.close()
            raise RuntimeError("isolated_sign_in_required")
        return conn

    return embedded


def _verify_tables(connect):
    # No migrations or provisioning on web boot. Do not select real intake data.
    with closing(connect()) as connection, closing(connection.cursor()) as cursor:
        if getattr(connection, "autocommit", False) is True:
            raise ValueError("requester_prefill_requires_transactions")
        cursor.execute(_QUERY_STATE)
        cursor.execute(_QUERY_PREFILL)


def _exchange(client_id, secret, redirect, code, pending):
    # Explicit direct provider connection, no browser HTTP credentials or ambient proxy.
    with httpx.Client(trust_env=False) as client:
        return exchange_github_actor(client, client_id=client_id, client_secret=secret,
                                     code=code, pending=pending, configured_redirect=redirect)


def _configured_handoff(app, store):
    from .ordinary_intake import VerifiedOrdinaryRequest, accept_ordinary_request
    from .requester_reports import configured_reports

    app_id = os.getenv("NICO_REQUESTER_GITHUB_APP_ID", "")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", app_id):
        raise ValueError("invalid_requester_app_id")

    def resolve(session, intake, *, reserved_commit=None):
        with httpx.Client(trust_env=False) as client:
            return resolve_target(client, session, app_id=int(app_id), repository=intake.repository,
                                  reserved_commit=reserved_commit)

    def recheck(session, intake, record):
        # SQL can commit before either the dispatch acknowledgment or the
        # short-lived browser receipt. Only a matching durable reservation
        # switches the provider check from first admission to immutable retry.
        from .github_requester_standing import Standing
        from .intake_binding import bind_verified_intake

        run_id = record["run_id"]
        reservation = app.state.comprehensive_api_controller._service.load_public_intake(run_id)
        if reservation is None:
            return None if record["accepted"] else resolve(session, intake)
        payload = reservation["payload"]
        target = record["target"]
        standing = Standing(**target["standing"])
        intent = bind_verified_intake(
            run_id, authority=standing, source_commit=target["commit"], full_name=intake.full_name,
            permission_attested=intake.permission_attested, terms_revision=intake.terms_shown,
            automatic=intake.launch_id is not None,
        )
        binding = VerifiedOrdinaryRequest(
            intent, standing, target["commit"], target["repository"], intake.locale, pilot=pilot_scope is not None,
            automatic=intake.launch_id is not None,
        ).fields()
        status = reservation["status"]
        if (status not in ("acquiring", "accepted") or (record["accepted"] and status != "accepted")
                or payload.get("requester_binding") != binding or payload.get("run_id") != run_id
                or payload.get("provider") != "github" or payload.get("repository") != target["repository"]
                or payload.get("report_language") != intake.locale):
            return None
        pinned = reservation["accepted_commit_sha"] if status == "accepted" else payload.get("expected_commit_sha")
        if pinned != target["commit"]:
            return None
        return resolve(session, intake, reserved_commit=pinned)

    secret = os.environ["NICO_REQUESTER_GITHUB_CLIENT_SECRET"].encode("ascii")
    key = hmac.digest(secret, b"nico ordinary requester run identity v1", "sha256")
    pilot_scope = getattr(app.state, "requester_pilot_scope", None)
    try:
        reports = configured_reports(app, _configured_factory(app), pilot_scope=pilot_scope)
    except Exception:
        # Leave the existing handoff available when canonical storage fails
        # its read probe. No private read can rely on an unverified store.
        reports = None
    return OrdinaryRequesterHandoff(
        resolve_target=resolve, recheck_target=recheck, accept=accept_ordinary_request,
        clock=monotonic, key=key, store=store, reports=reports,
        pilot_scope=pilot_scope, pinned_scope=pinned_request_scope(app),
    )


def _unmounted_handoff(_resumed):
    raise RuntimeError("requester_prefill_handoff_not_composed")


class _Retention:
    """Own expiry for only the two short-lived requester tables."""
    interval = 30
    max_age = 60

    def __init__(self, state_store, prefill_store, handoff=None):
        self.handoff = handoff
        self.state_store = state_store
        self.prefill_store = prefill_store
        self.last_clean = None

    def ready(self):
        return self.last_clean is not None and monotonic() - self.last_clean <= self.max_age

    def prune(self):
        if self.handoff is not None:
            self.handoff.prune_expired()
        self.state_store.prune_expired(time())
        self.prefill_store.prune_expired()

    async def sweep(self):
        try:
            await run_in_threadpool(self.prune)
        except Exception:
            self.last_clean = None  # Fail closed without logging row descriptions.
        else:
            self.last_clean = monotonic()

    def attach(self, app, *, issuer=False, pilot=False):
        original = app.router.lifespan_context

        @asynccontextmanager
        async def lifespan(target):
            async with original(target) as state:
                halt = Event()
                await self.sweep()

                async def worker():
                    while not halt.is_set():
                        try:
                            await wait_for(halt.wait(), self.interval)
                        except TimeoutError:
                            await self.sweep()

                task = create_task(worker())
                issue_task = None
                if issuer:
                    from .issuer_worker import maintain_requester_issuance
                    issue_task = create_task(maintain_requester_issuance(
                        target, halt, interval=_ISSUER_INTERVAL_SECONDS, pilot=pilot))
                try:
                    yield state
                finally:
                    halt.set()
                    if issue_task is not None:
                        issue_task.cancel()
                        with suppress(CancelledError):
                            await issue_task
                        target.state.requester_issuer_status = "stopped"
                    await task
                    self.last_clean = None

        app.router.lifespan_context = lifespan


def _entry_open():
    # A local veto only. Never infer permission from the front end or a cookie.
    return os.getenv("NICO_REQUESTER_ENTRY_ENABLED") == "1"


def _application_revision():
    # Same native-only identity rule as the operator proof header. This is
    # an application observation, never a provider deployment attestation.
    sha = os.getenv("RAILWAY_GIT_COMMIT_SHA", "")
    pin = os.getenv("NICO_RELEASE_COMMIT_SHA")
    if re.fullmatch(r"[0-9a-f]{40}", sha) and sha != "0" * 40 and (not pin or pin == sha):
        return sha
    return None


def install_observed_requester(app):
    """Wrap the final production mount, including a deliberately closed boot."""
    from nico import requester_lifecycle as lifecycle

    revision = _application_revision()
    prefill = os.getenv("NICO_REQUESTER_PREFILL_ENABLED")
    app.state.requester_production_mount = True
    registered = install_requester_prefill(app)
    routes = tuple(app.routes)
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(target):
        async with original(target) as state:
            # Mint after worker startup, never in a shared parent/import.
            pid, generation = os.getpid(), uuid4().hex

            def observe():
                if (os.getpid() != pid or not revision or revision != _application_revision()
                        or os.getenv("NICO_REQUESTER_PILOT_ONLY", "0") != "0"
                        or getattr(target.state, "requester_prefill_enabled", None) is not registered
                        or tuple(target.routes) != routes):
                    return None
                return {
                    "process_generation": generation,
                    "application_revision": revision,
                    "entry_veto": not _entry_open(),
                    "requester_routes_registered": registered,
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                }

            def startup_view():
                if prefill != os.getenv("NICO_REQUESTER_PREFILL_ENABLED"):
                    return None
                view = observe()
                if view is not None:
                    view["prefill_enabled"] = prefill == "1" if prefill in ("0", "1") else None
                return view

            target.state.requester_veto_observer = observe
            try:
                if lifecycle.requested():
                    await run_in_threadpool(lifecycle.start, startup_view)
                yield state
            finally:
                target.state.requester_veto_observer = None
                if lifecycle.requested():
                    await run_in_threadpool(lifecycle.stop, startup_view)

    app.router.lifespan_context = lifespan


async def _require_entry(request: Request):
    bound = getattr(request.app.state, "requester_tls_admission", None)
    if bound is not None and (
        request.scope.get("nico.requester") is not bound or not bound.current()
    ):
        raise HTTPException(404, detail="not_found", headers={"Cache-Control": "private, no-store"})
    if _entry_open():
        return
    # An already mounted private issuer may still withdraw a grant. The
    # original handler also requires the bound policy and exact revision.
    if request.path_params.get("operation") == "revoke":
        from .issuer_policy import native_issuer_origin
        if native_issuer_origin(request):
            return
    raise HTTPException(404, detail="not_found", headers={"Cache-Control": "private, no-store"})


async def _track_requester(request: Request):
    # Runs after the existing entry gate. Never obstruct native withdrawal.
    if request.path_params.get("operation") == "revoke":
        yield
        return
    from nico.requester_activity import activity

    async with activity(request.app):
        yield


def install_requester_prefill(app, *, pilot=False):
    """Mount commissioned requester routes and maintenance on the existing application."""
    # A typo or an enabled pilot on the regular API must never select live dispatch.
    from .requester_origin import requested, authorized
    dedicated = requested()
    admission = authorized() if dedicated else None
    if dedicated and (pilot or admission is None
                      or getattr(app.state, "requester_tls_admission", None) != admission):
        return False
    if not dedicated and getattr(app.state, "requester_tls_admission", None) is not None:
        return False
    mode = os.getenv("NICO_REQUESTER_PILOT_ONLY", "0")
    if mode != ("1" if pilot else "0"):
        return False
    if getattr(app.state, "requester_prefill_enabled", False):
        return (pilot or _entry_open()) and (getattr(app.state, "requester_pilot_scope", None) is not None) == pilot
    app.state.requester_prefill_enabled = False
    app.state.requester_handoff_enabled = False
    app.state.requester_progress_enabled = False
    app.state.requester_reports_enabled = False
    app.state.requester_issuer_status = "disabled"
    if ((not pilot and not _entry_open())
            or os.getenv("NICO_REQUESTER_PREFILL_ENABLED") != "1"
            or os.getenv("NICO_REQUESTER_PREFILL_RETENTION_VERIFIED") != "1"):
        return False
    origin = os.getenv("NICO_REQUESTER_ORIGIN", "")
    redirect = os.getenv("NICO_REQUESTER_GITHUB_CALLBACK", "")
    client_id = os.getenv("NICO_REQUESTER_GITHUB_CLIENT_ID", "")
    secret = os.getenv("NICO_REQUESTER_GITHUB_CLIENT_SECRET", "")
    terms = os.getenv("NICO_REQUESTER_TERMS_REVISION", "")
    backend = os.getenv("NICO_REQUESTER_BACKEND_ORIGIN", "")
    if dedicated:
        if origin != backend or origin != admission.origin:
            return False
    elif not approved_origins(origin, backend):
        return False
    callback_path = "/internal/requester-pilot/self-serve/railway-callback" if pilot else CALLBACK
    if (os.getenv("NICO_REQUESTER_DIRECT_RETURN_ENABLED") != "1" or (origin == backend and not dedicated)
            or redirect != backend + callback_path or not _TERMS.fullmatch(terms)
            or not _CLIENT_ID.fullmatch(client_id) or not 1 <= len(secret) <= 256
            or not secret.isascii() or not secret.isalnum()):
        return False
    admission_mode = os.getenv("NICO_REQUESTER_REQUIRE_PINNED_ADMISSION", "0")
    if admission_mode not in ("0", "1"):
        return False
    app.state.requester_pilot_scope = None
    app.state.requester_pinned_scope = None
    if pilot or admission_mode == "1":
        policy = current_native_policy(pilot=True)
        if (os.getenv("NICO_REQUESTER_HANDOFF_ENABLED") != "1" or policy is None
                or str(policy.app_id) != os.getenv("NICO_REQUESTER_GITHUB_APP_ID")):
            return False
        if pilot:
            from scripts.requester_pilot import InertPilotController
            controller = getattr(app.state, "comprehensive_api_controller", None)
            if type(controller) is not InertPilotController or controller._pilot_scope != policy:
                return False
            app.state.requester_pilot_scope = policy
        app.state.requester_pinned_scope = policy
    try:
        connect = _signin_factory(app, pilot=pilot, admission=admission)
        store = SqlRequesterPrefill(connect, dialect="postgres", clock=time)
        state = SqlOAuthStateStore(connect, dialect="postgres")
        handoff = (_configured_handoff(app, store)
                   if os.getenv("NICO_REQUESTER_HANDOFF_ENABLED") == "1" else None)
        if app.state.requester_pinned_scope is not None and (handoff.reports is None or not handoff.reports.delivery_ready):
            return False
        retention = _Retention(state, store, handoff)
        options = {}
        if dedicated:
            if handoff is None or handoff.reports is None or not handoff.reports.delivery_ready:
                return False
            options["admission"] = admission
        flow = GithubAppFlow(state, configured_redirect=redirect, clock=time, **options)
        direct = DirectReturn(connect, dialect="postgres", front=origin, backend=backend,
                              client_id=client_id, secret=secret, clock=time, pilot=pilot, **options)
        router = compose_requester_prefill(
            PrefillDependencies(origin, client_id, flow, lambda: terms,
                                partial(_exchange, client_id, secret, redirect),
                                _unmounted_handoff, accept_new_intake=retention.ready, direct=direct),
            sessions=PrefillBrowserReceipts(store), store=store, handoff=handoff,
        )
        _verify_tables(connect)
        mounted = [router]
        native_issuer = False
        if handoff is not None:
            if handoff.reports is None:
                unavailable = APIRouter(prefix="/requester/self-serve/direct-v1", include_in_schema=False)

                @unavailable.post("/progress")
                @unavailable.post("/download")
                def storage_unavailable():
                    return JSONResponse({"reason": "requester_report_storage_unavailable"}, status_code=503,
                                        headers={"Cache-Control": "private, no-store"})

                mounted.append(unavailable)
            else:
                from .report_issuance import requester_issuance_router

                mounted.append(handoff.reports.router(handoff, browser_origin=origin, direct=direct))
                if handoff.reports.delivery_ready:
                    native_issuer = os.getenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED") == "1"
                    mounted.append(requester_issuance_router(handoff.reports.store, automatic=native_issuer, pilot=pilot))
    except Exception:
        # Provider, DSN, or schema errors must not leak or disturb ordinary boot.
        return False
    for part in mounted:
        app.include_router(part, dependencies=[] if pilot else [Depends(_require_entry), Depends(_track_requester)])
    retention.attach(app, issuer=native_issuer, pilot=pilot)
    app.state.requester_prefill_enabled = True
    app.state.requester_handoff_enabled = handoff is not None
    app.state.requester_progress_enabled = handoff is not None and handoff.reports is not None
    app.state.requester_reports_enabled = app.state.requester_progress_enabled and handoff.reports.delivery_ready
    return True
