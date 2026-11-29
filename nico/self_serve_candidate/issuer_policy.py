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
    policy: Literal["ordinary-zero-review-en-es-MX-v1", "ordinary-zero-review-en-es-MX-v2"]
    recipient_actor_id: PositiveId
    app_id: PositiveId
    installation_id: PositiveId
    repository_id: PositiveId
    commit_sha: Annotated[str, Field(min_length=40, max_length=40, pattern="^[0-9a-f]{40}$")] | None = None
    commit_source: Literal["accepted_request"] | None = None

    @model_validator(mode="after")
    def require_explicit_commit_scope(self):
        if self.policy.endswith("-v1"):
            if self.commit_sha is None or self.commit_source is not None:
                raise ValueError("exact_commit_delegation_required")
        elif self.commit_sha is not None or self.commit_source != "accepted_request":
            raise ValueError("accepted_request_commit_delegation_required")
        return self

    def allows_commit(self, commit):
        return (type(commit) is str and re.fullmatch("[0-9a-f]{40}", commit) is not None
                and (self.commit_source == "accepted_request" or self.commit_sha == commit))

    def matches(self, run):
        return (self.recipient_actor_id == run.actor_id and self.app_id == run.scope.app_id
                and self.installation_id == run.scope.installation_id
                and self.repository_id == run.scope.repository_id and self.allows_commit(run.commit))


# A request header, cookie or API parameter cannot supply this process-local object.
_NATIVE_ISSUER = object()


def current_native_policy():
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
            return IssuerPolicy.model_validate_json(data)
    except (OSError, ValueError):
        return None
    return None


def native_issuer_origin(request):
    halt = request.scope.get("nico.requester_issuer_halt")
    return request.scope.get("nico.requester_issuer") is _NATIVE_ISSUER and (halt is None or not halt.is_set())


def bound_native_policy(request, policy):
    return type(policy) is IssuerPolicy and native_issuer_origin(request) and current_native_policy() == policy
