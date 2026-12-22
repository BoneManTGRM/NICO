"""An exact delegation supplied by the issuer's operator outside requester intake."""
import os
from pathlib import Path
import re
from stat import S_ISREG
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


PositiveId = Annotated[int, Field(gt=0, lt=2**63)]


class IssuerPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    policy: Literal["ordinary-zero-review-en-es-MX-v1", "ordinary-zero-review-en-es-MX-v2",
                    "ordinary-zero-review-en-es-MX-v3"]
    recipient_actor_id: PositiveId
    app_id: PositiveId
    installation_id: PositiveId
    repository_id: PositiveId | Literal["accepted_request"]
    commit_sha: Annotated[str, Field(min_length=40, max_length=40, pattern="^[0-9a-f]{40}$")] | None = None
    commit_source: Literal["accepted_request"] | None = None

    @model_validator(mode="after")
    def require_explicit_commit_scope(self):
        # Only explicit v3 delegates repository selection to verified intake.
        # Recipient, App and installation are still exact operator bindings.
        if self.from_installation != (self.repository_id == "accepted_request"):
            raise ValueError("explicit_repository_scope_required")
        if self.policy.endswith("-v1"):
            if self.commit_sha is None or self.commit_source is not None:
                raise ValueError("exact_commit_delegation_required")
        elif self.commit_sha is not None or self.commit_source != "accepted_request":
            raise ValueError("accepted_request_commit_delegation_required")
        return self

    @property
    def from_installation(self):
        return self.policy == "ordinary-zero-review-en-es-MX-v3"

    def allows_commit(self, commit):
        return (type(commit) is str and re.fullmatch("[0-9a-f]{40}", commit) is not None
                and (self.commit_source == "accepted_request" or self.commit_sha == commit))

    def matches_scope(self, actor_id, scope, commit):
        return (self.recipient_actor_id == actor_id and self.app_id == scope.app_id
                and self.installation_id == scope.installation_id
                and type(scope.repository_id) is int and scope.repository_id > 0
                and (self.from_installation or self.repository_id == scope.repository_id)
                and self.allows_commit(commit))

    def matches(self, run):
        return self.matches_scope(run.actor_id, run.scope, run.commit)

    def allows_pinned_request(self, actor_id, scope, commit):
        # A replacement configuration cannot silently expand a running pinned admission.
        return self.matches_scope(actor_id, scope, commit) and current_native_policy(pilot=True) == self


# A request header, cookie or API parameter cannot supply this process-local object.
_NATIVE_ISSUER = object()


def current_native_policy(*, pilot=False):
    if os.getenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED") != "1":
        return None
    path = Path(os.getenv("NICO_REQUESTER_ISSUER_POLICY_FILE", ""))
    if not path.is_absolute():
        return None
    try:
        # Secret/config mounts may use symlinks. Validate the opened file itself.
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not S_ISREG(os.fstat(descriptor).st_mode):
                return None
            data = os.read(descriptor, 4097)
        finally:
            os.close(descriptor)
        if len(data) <= 4096:
            policy = IssuerPolicy.model_validate_json(data)
            if not pilot or policy.commit_sha is not None:
                return policy
    except (OSError, ValueError):
        return None
    return None


def native_issuer_origin(request):
    halt = request.scope.get("nico.requester_issuer_halt")
    return request.scope.get("nico.requester_issuer") is _NATIVE_ISSUER and (halt is None or not halt.is_set())


def pinned_request_scope(app):
    return getattr(app.state, "requester_pinned_scope", None) or getattr(app.state, "requester_pilot_scope", None)


def bound_native_policy(request, policy):
    if type(policy) is not IssuerPolicy or not native_issuer_origin(request):
        return False
    pinned = pinned_request_scope(request.app)
    return (pinned is None or pinned == policy) and current_native_policy(pilot=pinned is not None) == policy
