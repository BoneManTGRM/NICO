"""Authenticated requester admission through the existing ordinary assessment intake."""
from dataclasses import dataclass
from hashlib import sha256
import logging

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from .github_requester_standing import Standing
from .intake_binding import IntakeBinding, bind_verified_intake, normalized_requester_name
from .issuer_policy import current_native_policy, pinned_request_scope
from .pending_intake import PendingIntake
from .run_identity import is_requester_run_id


class OrdinaryIntakeDenied(PermissionError):
    """The durable request does not match the verified requester or target."""


class OrdinaryIntakePending(RuntimeError):
    """Another holder of this reservation is still admitting the same request."""


@dataclass(frozen=True)
class VerifiedOrdinaryRequest:
    binding: IntakeBinding
    authority: Standing
    source_commit: str
    repository: str
    report_language: str
    pilot: bool = False
    automatic: bool = False

    def reservation_payload(self, payload):
        # Refuse a changed target even if a legacy repository normalizer
        # interprets a provider-confirmed name differently (e.g. a .git infix).
        if (payload.get("run_id") != self.binding.run_id
                or payload.get("provider") != "github"
                or payload.get("repository") != self.repository
                or payload.get("expected_commit_sha") != self.source_commit
                or payload.get("report_language") != self.report_language):
            raise OrdinaryIntakeDenied("requester_intake_mismatch")
        return {**payload, "requester_binding": self.fields()}

    def fields(self):
        fields = dict(actor_id=self.authority.actor_id, app_id=self.authority.app_id,
                    installation_id=self.authority.installation_id,
                    repository_id=self.authority.repository_id, source_commit=self.source_commit,
                    request_sha256=self.binding.request_sha256)
        if self.automatic and not self.pilot:
            fields["automatic_report"] = True
        if self.pilot:
            fields["pilot"] = True
        return fields


class RequesterContinuation:
    """Recheck requester authority after the ordinary dispatcher acquires its run lock."""

    def __init__(self, controller, can_continue, *, record_pinned_start=False):
        self._controller = controller
        self._service = controller._service
        self._can_continue = can_continue
        self._record_pinned_start = record_pinned_start

    def continue_run(self, run_id, payload, *, browser_projection):
        if self._can_continue(run_id):
            if self._record_pinned_start:
                # Count starts after the distributed lock and authorization check.
                logging.getLogger("uvicorn.error").info(
                    "NICO_REQUESTER_WORKER_START_V1 run_sha256=%s", sha256(run_id.encode("ascii")).hexdigest())
            return self._controller.continue_run(run_id, payload, browser_projection=browser_projection)


def accept_ordinary_request(request: Request, *, run_id: str, authority: Standing,
                            source_commit: str, intake: PendingIntake, verify_continuation=None) -> str:
    from nico import comprehensive_api_routes as ordinary
    from nico.comprehensive_run_store import ComprehensiveRunConflict

    from . import receiver_runtime
    if receiver_runtime._G_PROFILE is not None and receiver_runtime._first.get() is None:
        raise OrdinaryIntakeDenied("requester_authority_required")
    if not is_requester_run_id(run_id):
        raise OrdinaryIntakeDenied("invalid_requester_run_id")
    binding = bind_verified_intake(
        run_id, authority=authority, source_commit=source_commit, full_name=intake.full_name,
        permission_attested=intake.permission_attested, terms_revision=intake.terms_shown,
        automatic=intake.launch_id is not None,
    )
    repository = intake.repository.removeprefix("https://github.com/").rstrip("/")
    pilot_scope = getattr(request.app.state, "requester_pilot_scope", None)
    scope = pinned_request_scope(request.app)
    if intake.launch_id is not None:
        policy = current_native_policy()
        if (scope is not None or pilot_scope is not None or policy is None or not policy.from_installation
                or not policy.matches_scope(authority.actor_id, authority, source_commit)):
            raise OrdinaryIntakeDenied("automatic_scope_unavailable")
        # A temporary issuer outage is not a denial of GitHub authority. Keep
        # this handoff retryable, without admitting a different assessment.
        if getattr(request.app.state, "requester_issuer_status", None) != "ready":
            raise OrdinaryIntakePending("automatic_issuer_unavailable")
    if scope is not None and (verify_continuation is None
                              or not scope.allows_pinned_request(authority.actor_id, authority, source_commit)):
        raise OrdinaryIntakeDenied("requester_authority_required")
    from nico.requester_activity import require_current_attempt, record_request_evidence

    require_current_attempt()
    verified = VerifiedOrdinaryRequest(binding, authority, source_commit, repository, intake.locale,
                                       pilot=pilot_scope is not None, automatic=intake.launch_id is not None)
    # An internal Request supplies the same app/controller, with no specialist
    # credentials. The verified object is inaccessible to the public JSON route.
    internal = Request({**request.scope, "headers": [], "state": {},
                        "nico.verified_ordinary_request": verified})
    controller = ordinary._controller(internal)
    service = ordinary._service(controller)
    payload = {
        "run_id": run_id, "repository": repository, "provider": "github",
        "expected_commit_sha": source_commit, "report_language": intake.locale,
        "authorized_by": f"github-user-{authority.actor_id}",
        "authorized": True, "authorization_confirmed": True,
        "client_name": repository.split("/", 1)[0], "project_name": repository,
        "customer_id": f"github-user-{authority.actor_id}",
        "project_id": f"github-repository-{authority.repository_id}",
        "human_evidence": {"stakeholder_context": {"evidence": {
            # The automatic form designates the authenticated GitHub account
            # when no display name is given. Never invent a person's name.
            "primary_technical_contact": [
                normalized_requester_name(intake.full_name) or f"github-user-{authority.actor_id}"
            ],
            "access_method": ["Public GitHub source with GitHub App requester verification"],
            "authorized_scope": [f"{repository} at {source_commit}"],
        }}},
    }
    try:
        # Use the fully composed intake, including its engagement and language gates.
        result = ordinary._intake(internal, payload)
    except ComprehensiveRunConflict as exc:
        raise OrdinaryIntakeDenied("requester_intake_conflict") from exc
    reservation = service.load_public_intake(run_id)
    if (not reservation or reservation["payload"].get("requester_binding") != verified.fields()
            or result.get("run_id") != run_id):
        raise OrdinaryIntakeDenied("requester_reservation_mismatch")
    if receiver_runtime._G_PROFILE is not None and (
            reservation["status"] != "accepted" or result.get("intake_reserved") is True):
        raise OrdinaryIntakeDenied("first_intake_unsettled")
    if reservation["status"] == "acquiring":
        # The run can commit just before a worker loses its reservation receipt.
        # Recover it behind fresh requester authorization, using ordinary identity checks.
        recovered = ordinary._matching_public_intake_response(
            internal, payload=reservation["payload"], expected_commit_sha_value=source_commit,
        )
        if recovered is None:
            raise OrdinaryIntakePending("requester_intake_pending")
        service.reconcile_public_intake_accepted(
            run_id=run_id, request_sha256=reservation["request_sha256"], commit_sha=source_commit,
        )
        reservation = service.load_public_intake(run_id)
        result = recovered
    elif reservation["status"] == "accepted" and result.get("intake_reserved") is True:
        # Another holder finished between the pending response and our durable read.
        result = ordinary._accepted_public_intake_response(internal, reservation)
    if (not reservation or reservation["status"] != "accepted"
            or reservation["accepted_commit_sha"] != source_commit
            or result.get("commit_sha") != source_commit):
        raise OrdinaryIntakeDenied("requester_intake_unaccepted")
    if receiver_runtime._G_PROFILE is not None:
        from .ipc_authority import finish_first
        finish_first(run_id)
        # A dispatcher must never inherit the one-use authorization.
        receiver_runtime._first.set(None)
    record_request_evidence(run_id, binding.request_sha256, source_commit)
    if result.get("terminal") is not True:
        # Resume the admitted run using the ordinary dispatcher. Its per-run
        # exclusions include the cross-worker advisory lock in PostgreSQL.
        if scope is not None:
            def still_authorized(candidate):
                return (candidate == run_id and verify_continuation(run_id)
                        and scope.allows_pinned_request(authority.actor_id, authority, source_commit))

            if not scope.allows_pinned_request(authority.actor_id, authority, source_commit):
                raise OrdinaryIntakeDenied("requester_authority_required")
            controller = RequesterContinuation(controller, still_authorized, record_pinned_start=True)
        dispatch = ordinary.dispatch_browser_continuation(controller, run_id=run_id, payload={})
        if dispatch.get("run_id") != run_id or dispatch.get("status") not in ("dispatched", "already_active"):
            raise RuntimeError("requester_dispatch_unconfirmed")
    return run_id


class ProtectRequesterRuns:
    """Keep requester runs off every legacy status, continuation and artifact URL."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"].partition("/assessment/comprehensive-run/")[2]
            run_id = path.partition("/")[0].strip()
            if is_requester_run_id(run_id):
                service = getattr(getattr(scope["app"].state, "comprehensive_api_controller", None),
                                  "_service", None)
                try:
                    row = await run_in_threadpool(service.load_public_intake, run_id)
                    private = row is not None and "requester_binding" in row["payload"]
                except Exception:
                    private = True
                if private:
                    response = JSONResponse({"detail": "not_found"}, status_code=404,
                                            headers={"Cache-Control": "private, no-store"})
                    return await response(scope, receive, send)
        await self.app(scope, receive, send)
