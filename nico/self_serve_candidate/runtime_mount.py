"""Opt-in registration of requester form recovery on the existing NICO API."""
from contextlib import closing
from functools import partial
import os
import re
from time import time

import httpx

from .github_oauth_exchange import exchange_github_actor
from .oauth_state import GithubAppFlow
from .oauth_state_store import SqlOAuthStateStore
from .prefill_browser_receipt import PrefillBrowserReceipts
from .prefill_http import PrefillDependencies
from .prefill_session import compose_requester_prefill
from .prefill_store import SqlRequesterPrefill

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


def _unmounted_handoff(_resumed):
    raise RuntimeError("requester_prefill_handoff_not_composed")


def install_requester_prefill(app):
    """Mount only after explicit commissioning. Never creates storage or jobs."""
    if getattr(app.state, "requester_prefill_enabled", False):
        return True
    app.state.requester_prefill_enabled = False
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
        flow = GithubAppFlow(SqlOAuthStateStore(connect, dialect="postgres"),
                             configured_redirect=redirect, clock=time)
        router = compose_requester_prefill(
            PrefillDependencies(origin, client_id, flow, lambda: terms,
                                partial(_exchange, client_id, secret, redirect),
                                _unmounted_handoff),
            sessions=PrefillBrowserReceipts(store), store=store,
        )
        _verify_tables(connect)
    except Exception:
        # Provider, DSN, or schema errors must not leak or disturb ordinary boot.
        return False
    app.include_router(router)
    app.state.requester_prefill_enabled = True
    return True
