"""Opt-in registration of requester form recovery on the existing NICO API."""
from asyncio import Event, create_task, wait_for
from contextlib import asynccontextmanager, closing
from functools import partial
import hmac
import os
import re
from time import monotonic, time

import httpx
from starlette.concurrency import run_in_threadpool

from .github_oauth_exchange import exchange_github_actor
from .github_target import resolve_target
from .oauth_state import GithubAppFlow
from .oauth_state_store import SqlOAuthStateStore
from .prefill_browser_receipt import PrefillBrowserReceipts
from .prefill_http import PrefillDependencies
from .prefill_session import compose_requester_prefill
from .prefill_store import SqlRequesterPrefill
from .requester_handoff import OrdinaryRequesterHandoff

_CALLBACK_PATH = "/requester/self-serve/callback"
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
    state = getattr(app.state, "comprehensive_runtime", {})
    if (getattr(store, "_dialect", None) != "postgres"
            or state.get("persistence_adapter") != "postgres"
            or state.get("survives_container_replacement_verified") is not True):
        raise ValueError("requester_prefill_requires_existing_verified_postgres")
    return store._connection_factory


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


def _configured_handoff(_app, store):
    from .ordinary_intake import accept_ordinary_request

    app_id = os.getenv("NICO_REQUESTER_GITHUB_APP_ID", "")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", app_id):
        raise ValueError("invalid_requester_app_id")

    def resolve(session, intake):
        with httpx.Client(trust_env=False) as client:
            return resolve_target(client, session, app_id=int(app_id), repository=intake.repository)

    secret = os.environ["NICO_REQUESTER_GITHUB_CLIENT_SECRET"].encode("ascii")
    key = hmac.digest(secret, b"nico ordinary requester run identity v1", "sha256")
    return OrdinaryRequesterHandoff(
        resolve_target=resolve, accept=accept_ordinary_request, clock=monotonic, key=key, store=store,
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

    def attach(self, app):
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
                try:
                    yield state
                finally:
                    halt.set()
                    await task
                    self.last_clean = None

        app.router.lifespan_context = lifespan


def install_requester_prefill(app):
    """Mount only after explicit commissioning. Never creates storage or jobs."""
    if getattr(app.state, "requester_prefill_enabled", False):
        return True
    app.state.requester_prefill_enabled = False
    app.state.requester_handoff_enabled = False
    if (os.getenv("NICO_REQUESTER_PREFILL_ENABLED") != "1"
            or os.getenv("NICO_REQUESTER_PREFILL_RETENTION_VERIFIED") != "1"):
        return False
    origin = os.getenv("NICO_REQUESTER_ORIGIN", "")
    redirect = os.getenv("NICO_REQUESTER_GITHUB_CALLBACK", "")
    client_id = os.getenv("NICO_REQUESTER_GITHUB_CLIENT_ID", "")
    secret = os.getenv("NICO_REQUESTER_GITHUB_CLIENT_SECRET", "")
    terms = os.getenv("NICO_REQUESTER_TERMS_REVISION", "")
    if (redirect != origin + _CALLBACK_PATH or not _TERMS.fullmatch(terms)
            or not _CLIENT_ID.fullmatch(client_id) or not 1 <= len(secret) <= 256
            or not secret.isascii() or not secret.isalnum()):
        return False
    try:
        connect = _configured_factory(app)
        store = SqlRequesterPrefill(connect, dialect="postgres", clock=time)
        state = SqlOAuthStateStore(connect, dialect="postgres")
        handoff = (_configured_handoff(app, store)
                   if os.getenv("NICO_REQUESTER_HANDOFF_ENABLED") == "1" else None)
        retention = _Retention(state, store, handoff)
        flow = GithubAppFlow(state, configured_redirect=redirect, clock=time)
        router = compose_requester_prefill(
            PrefillDependencies(origin, client_id, flow, lambda: terms,
                                partial(_exchange, client_id, secret, redirect),
                                _unmounted_handoff, accept_new_intake=retention.ready),
            sessions=PrefillBrowserReceipts(store), store=store, handoff=handoff,
        )
        _verify_tables(connect)
    except Exception:
        # Provider, DSN, or schema errors must not leak or disturb ordinary boot.
        return False
    app.include_router(router)
    retention.attach(app)
    app.state.requester_prefill_enabled = True
    app.state.requester_handoff_enabled = handoff is not None
    return True
