"""Private, read-only producer for qualification readiness; no binding by default.

The protected host supplies a locked primary projection, an independently
authenticated current external journal observation, and its existing event
issuer. This module cannot provision storage, mint trust, or disclose a holdout.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from typing import Callable

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico.ordinary_review_sessions_v1 import require


@dataclass(frozen=True, slots=True)
class HistoryState:
    primary_uuid: str
    restore_generation_sha256: str
    claims_sha256: str
    withdrawals_sha256: str


@dataclass(frozen=True, slots=True)
class AuthenticatedJournalObservation:
    # A private operator-supplied adapter must authenticate the current journal
    # head, its standing, and completeness before returning this projection.
    # This dataclass does not constitute authentication on its own.
    journal_id: str
    request_sha256: str
    observed_at: datetime
    expires_at: datetime
    state: HistoryState


@dataclass(frozen=True, slots=True)
class ReadOnlyHistoryInspector:
    # Fixed by the protected deployment, never learned from an observation.
    primary_uuid: str
    journal_id: str
    opener_principal: str
    release_root: str
    inventory_sha256: str
    authorization_sha256: str
    restore_generation_sha256: str
    source_commitment: str
    oracle_commitment: str
    # Raises on loss of the same locked primary snapshot; does not acquire a lock.
    require_primary_read_lock: Callable[[], None]
    read_primary: Callable[[], HistoryState]
    observe_authenticated_journal: Callable[[bytes], AuthenticatedJournalObservation]
    # Signs an observation only; never mutates either journal or opens evidence.
    sign_event: Callable[[dict], bytes]
    authenticate_event: Callable[[bytes], q.VerifiedEvent]

    def inspect_history(self, *, request: bytes) -> bytes:
        start = datetime.now(UTC)
        require(type(request) is bytes and 0 < len(request) <= 2048)
        body = json.loads(request)
        require(type(body) is list and len(body) == 8 and c.encode(body) == request)
        request_kind, nonce, *pins = body
        require(request_kind == "nico.qualification.inspect.v1"
                and c.identifier(nonce)
                and pins == [self.release_root, self.inventory_sha256,
                             self.authorization_sha256, self.restore_generation_sha256,
                             self.source_commitment, self.oracle_commitment]
                and all(c.identifier(pin) for pin in pins))
        digest = c.digest(request)
        self.require_primary_read_lock()
        primary = self.read_primary()
        require(type(primary) is HistoryState
                and primary.primary_uuid == self.primary_uuid
                and primary.restore_generation_sha256 == self.restore_generation_sha256
                and c.identifier(primary.claims_sha256)
                and c.identifier(primary.withdrawals_sha256))
        current = self.observe_authenticated_journal(request)
        self.require_primary_read_lock()
        require(type(current) is AuthenticatedJournalObservation
                and current.journal_id == self.journal_id
                and current.request_sha256 == digest
                and type(current.state) is HistoryState and current.state == primary
                and type(current.observed_at) is datetime and current.observed_at.tzinfo is UTC
                and type(current.expires_at) is datetime and current.expires_at.tzinfo is UTC
                and start <= current.observed_at <= datetime.now(UTC) < current.expires_at)
        expiry = min(current.expires_at, start + timedelta(seconds=30))
        require(datetime.now(UTC) < expiry)
        claims = {
            "purpose": request_kind, "request_sha256": digest,
            "claims_sha256": primary.claims_sha256,
            "withdrawals_sha256": primary.withdrawals_sha256,
            "expires_at": c.stamp(expiry),
        }
        signed = self.sign_event(dict(claims))
        require(type(signed) is bytes and 0 < len(signed) <= 262144)
        event = self.authenticate_event(signed)
        self.require_primary_read_lock()
        require(type(event) is q.VerifiedEvent and event.principal == self.opener_principal
                and type(event.claims) is dict and event.claims == claims
                and type(event.recorded_at) is datetime and event.recorded_at.tzinfo is UTC
                and current.observed_at <= event.recorded_at <= datetime.now(UTC) < expiry)
        return signed
