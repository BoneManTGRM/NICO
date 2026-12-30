"""Opt-in registration of requester form recovery on the existing NICO API."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hmac
import os
import re
from time import monotonic, time
from uuid import uuid4

import httpx
from fastapi import Depends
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

_TERMS = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_CLIENT_ID = re.compile(r"[A-Za-z0-9_]{5,128}")
from .runtime_mount import (
    _configured_factory, _verify_tables, _exchange, _unmounted_handoff,
    _Retention, _application_revision, _entry_open, _require_entry, _track_requester,
)
from .receiver_runtime import enabled


def _configured_handoff(app, store):
    from .ordinary_intake import VerifiedOrdinaryRequest, accept_ordinary_request
    from .generation_reports import configured_reports

    app_id = os.getenv("NICO_REQUESTER_GITHUB_APP_ID", "")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", app_id):
        raise ValueError("invalid_requester_app_id")

    def resolve(session, intake, *, reserved_commit=None):
        with httpx.Client(trust_env=False) as client:
            target = resolve_target(client, session, app_id=int(app_id), repository=intake.repository,
                                    reserved_commit=reserved_commit)
            if target is None or target.standing.installation_id != 187067185:
                return None
            return target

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
    reports = configured_reports(app, _configured_factory(app), pilot_scope=pilot_scope)
    return OrdinaryRequesterHandoff(
        resolve_target=resolve, recheck_target=recheck, accept=accept_ordinary_request,
        clock=monotonic, key=key, store=store, reports=reports,
        pilot_scope=pilot_scope, pinned_scope=pinned_request_scope(app),
    )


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


def install_requester_prefill(app, *, pilot=False):
    """Mount commissioned requester routes and maintenance on the existing application."""
    # A typo or an enabled pilot on the regular API must never select live dispatch.
    from .requester_origin import requested, authorized
    if any(getattr(app.state, flag, False) for flag in (
            "requester_prefill_enabled", "requester_reports_enabled",
            "requester_handoff_enabled", "requester_progress_enabled")):
        raise RuntimeError("generation_mount_already_registered")
    app.state.requester_prefill_enabled = False
    app.state.requester_handoff_enabled = False
    app.state.requester_progress_enabled = False
    app.state.requester_reports_enabled = False
    app.state.requester_issuer_status = "disabled"
    if os.geteuid() == 10002:
        raise RuntimeError("requester principal cannot mount core storage")
    if pilot or not enabled() or not requested():
        return False
    from .requester_split import ACTIVE, CORE
    if (ACTIVE is None or os.getenv("NICO_ORDINARY_IPC") != "core"
            or getattr(app.state, "requester_ipc_epoch", None) is not ACTIVE):
        raise RuntimeError("generation requires admitted private core")
    ACTIVE.current(CORE)
    from .generation_signin import storage_factory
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
        connect = storage_factory(admission)
        store = SqlRequesterPrefill(connect, dialect="postgres", clock=time)
        state = SqlOAuthStateStore(connect, dialect="postgres")
        handoff = (_configured_handoff(app, store)
                   if os.getenv("NICO_REQUESTER_HANDOFF_ENABLED") == "1" else None)
        if handoff is None or handoff.reports is None or not handoff.reports.delivery_ready:
            return False
        retention = _Retention(state, store, handoff)
        options = {}
        options["admission"] = admission
        flow = GithubAppFlow(state, configured_redirect=redirect, clock=time, **options)
        direct = DirectReturn(connect, dialect="postgres", front=origin, backend=backend,
                              client_id=client_id, secret=secret, clock=time, pilot=pilot, **options)
        def owner_exchange(code, pending):
            ACTIVE.current(CORE)
            session = _exchange(client_id, secret, redirect, code, pending)
            ACTIVE.current(CORE)
            return session if session is not None and session.actor_id == 235159333 else None

        router = compose_requester_prefill(
            PrefillDependencies(origin, client_id, flow, lambda: terms,
                                owner_exchange,
                                _unmounted_handoff, accept_new_intake=retention.ready, direct=direct),
            sessions=PrefillBrowserReceipts(store), store=store, handoff=handoff,
        )
        _verify_tables(connect)
        from .report_issuance import requester_issuance_router
        native_issuer = os.getenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED") == "1"
        if not native_issuer:
            return False
        mounted = [router, handoff.reports.router(handoff, browser_origin=origin, direct=direct),
                   requester_issuance_router(handoff.reports.store, automatic=True, pilot=False)]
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
