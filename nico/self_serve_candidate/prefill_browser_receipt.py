"""Short-lived browser credential for form recovery only, not for reports or runs."""
from secrets import token_urlsafe

from fastapi import Request
from fastapi.responses import Response

from .prefill_session import RequesterBrowserSession
from .prefill_store import PREFILL_TTL_SECONDS, SqlRequesterPrefill
from .provider_download import VerifiedSession

_COOKIE = "__Host-nico_requester_prefill"


class PrefillBrowserReceipts:
    def __init__(self, store: SqlRequesterPrefill):
        self._store = store

    def issue(self, verified: VerifiedSession, response: Response) -> RequesterBrowserSession | None:
        if type(verified) is not VerifiedSession:
            return None
        handle = token_urlsafe(32)
        response.set_cookie(_COOKIE, handle, max_age=PREFILL_TTL_SECONDS, secure=True,
                            httponly=True, samesite="strict", path="/")
        return RequesterBrowserSession(verified.actor_id, handle)

    def resolve(self, request: Request) -> RequesterBrowserSession | None:
        values = []
        for header in request.headers.getlist("cookie"):
            for field in header.split(";"):
                name, separator, value = field.strip().partition("=")
                if separator and name == _COOKIE:
                    values.append(value)
        if len(values) != 1:
            return None
        try:
            actor_id = self._store.resolve_prefill_actor(receipt=values[0])
        except Exception:
            # An unavailable private store must not fall back to a claimed identity.
            return None
        return RequesterBrowserSession(actor_id, values[0]) if actor_id is not None else None
