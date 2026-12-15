"""Private host only. Establish a GitHub account, never a review permission.

The release supplies the registered callback and verified application store.
The host must check that exact HTTPS origin/path, deliver the start privately
with no-store and no-referrer, and clear the binding on every callback. It
alone retains a successful session in memory and handles expiry and logout.
No requester grant, repository access or token persistence here.
"""
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import os
import re
from secrets import compare_digest, token_urlsafe
from time import monotonic, time
from urllib.parse import urlencode
from weakref import WeakValueDictionary

import httpx

from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate.github_oauth_exchange import exchange_github_actor
from nico.self_serve_candidate.github_standing_client import _get, user_headers
from nico.self_serve_candidate.oauth_callback import complete_authorization
from nico.self_serve_candidate.oauth_state import GithubAppFlow, TTL_SECONDS
from nico.self_serve_candidate.oauth_state_store import SqlOAuthStateStore
from nico.self_serve_candidate.provider_download import VerifiedSession
from scripts.ordinary_reviewer_ingress_v1 import require_ingress


COOKIE = "__Host-nico_ordinary_review_oauth"
_ATTRIBUTES = "Path=/; Secure; HttpOnly; SameSite=Lax"
CLEAR_COOKIE = f"{COOKIE}=; Max-Age=0; {_ATTRIBUTES}"
_REDIRECT = re.compile(
    r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}/internal/ordinary-review/github-callback"
)


@dataclass(frozen=True, slots=True, repr=False)
class _Start:
    location: str
    cookie: str

    def __reduce_ex__(self, protocol):
        raise TypeError("private_identity_start_not_serializable")


def _operation_key(receipt, slot):
    """Bind the private operation in one-use state. Never send a receipt to GitHub."""
    if receipt is None and slot in ("owner", "reviewer"):
        operation = b"login\0" + slot.encode("ascii")
    elif slot is None and type(receipt) is str and re.fullmatch(r"[0-9a-f]{64}", receipt) and receipt.strip("0"):
        operation = b"delivery\0" + bytes.fromhex(receipt)
    else:
        raise ValueError("invalid_private_delivery_receipt")
    return sha256(b"nico.ordinary-review.oauth.v1\0" + operation).hexdigest()


def _client_id(redirect):
    # The dedicated path excludes requester, pilot and direct-return callbacks.
    client_id = os.getenv("NICO_REQUESTER_GITHUB_CLIENT_ID", "")
    secret = os.getenv("NICO_REQUESTER_GITHUB_CLIENT_SECRET", "")
    if (os.getenv("NICO_PRIVATE_ORDINARY_REVIEW_ENABLED") != "1"
            or os.getenv("NICO_REQUESTER_PILOT_ONLY", "0") != "0"
            or type(redirect) is not str or not _REDIRECT.fullmatch(redirect)
            or redirect == os.getenv("NICO_REQUESTER_GITHUB_CALLBACK")
            or not re.fullmatch(r"[A-Za-z0-9_]{5,128}", client_id)
            or not re.fullmatch(r"[A-Za-z0-9]{1,256}", secret)):
        raise PermissionError("private_identity_unavailable")
    return client_id


class PrivateIdentity:
    """Only construct inside custody with the release pin, never request data."""

    def __init__(self, store: ComprehensiveRunStore, redirect: str):
        if type(store) is not ComprehensiveRunStore or store._dialect != "postgres":
            raise PermissionError("private_identity_unavailable")
        self._client = _client_id(redirect)
        self._flow = GithubAppFlow(SqlOAuthStateStore(store._connection_factory, dialect="postgres"),
                                   configured_redirect=redirect, clock=time)
        # Reject a reconstructed or requester session, even for the same user.
        # Weak references cannot keep a token alive beyond the host's session.
        self._issued = WeakValueDictionary()

    def _configured(self):
        # Also guard use from a custodian shell and recheck after provider
        # I/O. An installation-time approval cannot outlive its evidence.
        require_ingress(self._flow.registered_callback)
        return _client_id(self._flow.registered_callback) == self._client

    def begin(self, *, receipt=None, slot=None) -> _Start:
        try:
            if not self._configured():
                raise PermissionError
            binding = token_urlsafe(32)
            params = self._flow.begin(trusted_browser_binding=binding, return_key=_operation_key(receipt, slot))
            params["client_id"] = self._client
            return _Start("https://github.com/login/oauth/authorize?" + urlencode(params),
                          f"{COOKIE}={binding}; Max-Age={TTL_SECONDS}; {_ATTRIBUTES}")
        except Exception:
            raise PermissionError("private_identity_start_denied") from None

    def _exchange(self, code, pending, *, expected_key):
        # complete_authorization has already committed one-use state consumption.
        if (pending.intake is not None or type(pending.return_key) is not str
                or not compare_digest(pending.return_key, expected_key) or not self._configured()):
            return None
        with httpx.Client(trust_env=False) as client:
            return exchange_github_actor(
                client, client_id=self._client, client_secret=os.environ["NICO_REQUESTER_GITHUB_CLIENT_SECRET"],
                code=code, pending=pending, configured_redirect=self._flow.registered_callback,
            )

    def finish(self, *, codes, states, binding_cookies, receipt=None, slot=None) -> VerifiedSession:
        """Pass all callback values and only values for COOKIE. Reject duplicates."""
        try:
            if not all(type(items) in (tuple, list) and len(items) == 1 and type(items[0]) is str
                       for items in (codes, states, binding_cookies)) or not self._configured():
                raise PermissionError
            session = complete_authorization(
                self._flow, codes=list(codes), states=list(states), binding_cookies=list(binding_cookies),
                exchange_verified=partial(self._exchange, expected_key=_operation_key(receipt, slot)),
            )
            if session is None or not self._configured():
                raise PermissionError
            self._issued[id(session)] = session
            return session
        except Exception:
            raise PermissionError("private_identity_signin_denied") from None

    def current(self, session: VerifiedSession) -> bool:
        """Fresh account check only. An active token does not prove a live host login."""
        try:
            if (type(session) is not VerifiedSession or self._issued.get(id(session)) is not session
                    or not self._configured()):
                return False
            started = monotonic()
            with httpx.Client(trust_env=False) as client:
                actor = _get(client, "/user", user_headers(session.token))
            return (actor.get("type") == "User" and type(actor.get("id")) is int
                    and actor["id"] == session.actor_id and self._configured()
                    and 0 <= monotonic() - started < 5)
        except Exception:
            return False
