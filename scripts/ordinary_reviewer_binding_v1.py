"""Validation shared by the private enrollment freeze and final preview."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import re

from nico.admin_security import require_comprehensive_operator
from nico.ordinary_architecture_review_export import _require
from nico.ordinary_continuity_review_v1 import ContinuityAccess, _live
from nico.ordinary_continuity_witness_v1 import SPECIALISTS

PURPOSE = "nico.ordinary-conformance-preview.v1"
_MAX_WINDOW = timedelta(minutes=30)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}")


@dataclass(frozen=True, slots=True, repr=False)
class VerifiedReviewerSession:
    """Named, live session tied by the trusted resolver to the credential."""
    principal: str
    session_id: str
    authority: str
    credential: str
    expires_at: datetime

    def __reduce_ex__(self, protocol):
        raise TypeError("reviewer_session_not_serializable")


@dataclass(frozen=True, slots=True, repr=False)
class VerifiedOwnerEnrollment:
    """Exact owner decision read afresh from existing authenticated custody."""
    owner: str
    purpose: str
    state: str
    authorized_at: datetime
    access: ContinuityAccess

    def __reduce_ex__(self, protocol):
        raise TypeError("reviewer_enrollment_not_serializable")


def _identifier(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _utc(value):
    return type(value) is datetime and value.tzinfo is UTC


def verify(session, grant, *, owner, purpose, freeze):
    """Validate only the already authenticated records from private custody."""
    now = datetime.now(UTC)
    _require(type(session) is VerifiedReviewerSession
             and _identifier(session.principal) and _identifier(session.session_id)
             and session.authority in (*SPECIALISTS, "nico_admin")
             and type(session.credential) is str and bool(session.credential)
             and _utc(session.expires_at) and now < session.expires_at)
    allowed, info = require_comprehensive_operator(session.credential)
    _require(allowed and info.get("authority") == session.authority)
    _require(type(grant) is VerifiedOwnerEnrollment and grant.owner == owner
             and grant.purpose == purpose and grant.state == "active"
             and _utc(grant.authorized_at) and grant.authorized_at <= now
             and type(grant.access) is ContinuityAccess)
    candidate = grant.access
    _require(_identifier(candidate.case_id) and candidate.reviewer == session.principal
             and _utc(candidate.expires_at) and _utc(candidate.retain_until)
             and now < candidate.expires_at <= candidate.retain_until
             and candidate.expires_at - grant.authorized_at <= _MAX_WINDOW
             and (candidate.inventory_sha256 is None) is freeze
             and (candidate.decisions_sha256 is None) is freeze)
    access = _live(session.principal, lambda: candidate, lambda: session.credential)
    _require(datetime.now(UTC) < min(session.expires_at, access.expires_at))
    return access
