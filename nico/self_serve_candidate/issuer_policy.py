"""An exact delegation supplied by the issuer's operator outside requester intake."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


PositiveId = Annotated[int, Field(gt=0, lt=2**63)]


class IssuerPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    policy: Literal["ordinary-zero-review-en-es-MX-v1"]
    recipient_actor_id: PositiveId
    app_id: PositiveId
    installation_id: PositiveId
    repository_id: PositiveId
    commit_sha: Annotated[str, Field(min_length=40, max_length=40, pattern="^[0-9a-f]{40}$")]

    def matches(self, run):
        return (self.recipient_actor_id == run.actor_id and self.app_id == run.scope.app_id
                and self.installation_id == run.scope.installation_id
                and self.repository_id == run.scope.repository_id and self.commit_sha == run.commit)
