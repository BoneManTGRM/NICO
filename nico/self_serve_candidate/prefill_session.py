"""Connect the one-time form store to trusted browser session services."""
from dataclasses import dataclass, field, replace
from typing import Protocol

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .oauth_callback import ResumedIntake
from .oauth_state import TOKEN
from .pending_intake import PendingIntake
from .prefill_http import PrefillDependencies, requester_prefill_router
from .prefill_store import SqlRequesterPrefill
from .provider_download import VerifiedSession
from .requester_handoff import OrdinaryRequesterHandoff


@dataclass(frozen=True)
class RequesterBrowserSession:
    actor_id: int
    handle: str = field(repr=False)


class RequesterBrowserSessions(Protocol):
    def issue(self, verified: VerifiedSession, response: Response) -> RequesterBrowserSession | None:
        """Rotate the server-verified session and set only its opaque browser cookie."""
        ...

    def resolve(self, request: Request) -> RequesterBrowserSession | None:
        """Verify the current, unexpired session server-side; never trust a claimed actor."""
        ...


def _valid(binding: object) -> bool:
    return (
        type(binding) is RequesterBrowserSession
        and type(binding.actor_id) is int
        and 0 < binding.actor_id < 2**63
        and type(binding.handle) is str
        and TOKEN.fullmatch(binding.handle) is not None
    )


def compose_requester_prefill(
    deps: PrefillDependencies, *, sessions: RequesterBrowserSessions, store: SqlRequesterPrefill,
    handoff: OrdinaryRequesterHandoff | None = None,
) -> APIRouter:
    """Compose the routes without enabling them on an app or starting any assessment."""
    def stage_prefill(resumed: ResumedIntake) -> Response:
        response = RedirectResponse(resumed.intake.assessment_path, status_code=303)
        binding = sessions.issue(resumed.session, response)
        if (not _valid(binding) or binding.actor_id != resumed.session.actor_id
                or binding.handle == resumed.session.token):
            return JSONResponse({"reason": "sign_in_unavailable"}, status_code=503)
        try:
            store.stage(actor_id=binding.actor_id, trusted_session=binding.handle, intake=resumed.intake)
        except Exception:
            # Drop the redirect and its cookies if the continuation could not be saved.
            # Storage exceptions can contain details from the private record.
            return JSONResponse({"reason": "prefill_unavailable"}, status_code=503)
        return response

    def consume(request: Request) -> PendingIntake | None:
        binding = sessions.resolve(request)
        if not _valid(binding):
            return None
        return store.consume(actor_id=binding.actor_id, trusted_session=binding.handle)

    return requester_prefill_router(
        replace(deps, handoff=stage_prefill, consume_prefill=consume), ordinary=handoff,
    )
