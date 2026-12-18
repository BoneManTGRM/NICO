"""Optional read-only R2 transport for a separately authorized custody journal.

No network setup, dependency installation, writes, credential loading, or
holdout operations. The protected host supplies a bucket-scoped S3 reader,
an independently authenticated verifier, and approved immutable genesis pins.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import ceil
from time import monotonic
from typing import Callable
from urllib.parse import urlsplit
from uuid import UUID
import re

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico.ordinary_review_sessions_v1 import require
from scripts.ordinary_qualification_history_inspector_v2 import (
    AuthenticatedJournalObservation,
    HistoryState,
)


_MAX_OBJECT = 16384
_MAX_RECORDS = 128
_OBSERVATION_SECONDS = 15
_MIN_IO_RESERVE_SECONDS = 3
_PURPOSE = "nico.qualification.journal-record.v1"
_FIELDS = frozenset({
    "purpose", "journal_id", "release_root", "sequence", "previous_sha256",
    "primary_uuid", "restore_generation_sha256", "claims_sha256", "withdrawals_sha256",
})


def _require_client_budget(client, deadline):
    # Socket timeouts do not bound a whole streamed response. Refuse
    # to start new I/O near expiry and reject late results separately.
    config = getattr(client.meta, "config", None)
    retries = getattr(config, "retries", None)
    require(type(retries) is dict)
    attempts = retries.get("total_max_attempts")
    connect = getattr(config, "connect_timeout", None)
    read = getattr(config, "read_timeout", None)
    require(type(attempts) is int and attempts == 1
            and type(connect) in (int, float) and 0 < connect <= 1
            and type(read) in (int, float) and 0 < read <= 1
            and monotonic() + _MIN_IO_RESERVE_SECONDS <= deadline)


@dataclass(frozen=True, slots=True, repr=False)
class JournalAppendCapacity:
    """Advisory readback; not a reservation, write proof, or opening authority."""

    authenticated_records: int
    free_slots: int
    required_slots: int
    read_elapsed_ms: int
    expires_at: datetime

    @property
    def has_capacity(self) -> bool:
        return datetime.now(UTC) < self.expires_at and self.free_slots >= self.required_slots


@dataclass(frozen=True, slots=True, repr=False)
class R2JournalReader:
    s3: object
    endpoint: str
    bucket: str
    journal_id: str
    release_root: str
    genesis_sha256: str
    journal_principal: str
    authenticate_record: Callable[[bytes], q.VerifiedEvent]

    def _prefix(self):
        endpoint = urlsplit(self.endpoint)
        require(endpoint.scheme == "https"
                and endpoint.netloc == endpoint.hostname
                and bool(re.fullmatch(r"[a-f0-9]{32}\.eu\.r2\.cloudflarestorage\.com",
                                      endpoint.hostname or ""))
                and not (endpoint.path or endpoint.query or endpoint.fragment)
                and self.s3.meta.endpoint_url == self.endpoint
                and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", self.bucket))
                and all(c.identifier(s) for s in (self.journal_id, self.release_root, self.genesis_sha256))
                and type(self.journal_principal) is str and bool(self.journal_principal))
        return "nico/qualification/" + self.journal_id + "/"

    def _listing(self, prefix, *, deadline=None):
        if deadline is not None:
            _require_client_budget(self.s3, deadline)
        listing = self.s3.list_objects_v2(
            Bucket=self.bucket, Prefix=prefix, MaxKeys=_MAX_RECORDS + 1,
        )
        require(type(listing) is dict and listing.get("IsTruncated") is False
                and not listing.get("NextContinuationToken"))
        objects = listing.get("Contents")
        # Missing genesis, listing gaps, extra keys and partial results all deny.
        require(type(objects) is list and 0 < len(objects) <= _MAX_RECORDS
                and listing.get("KeyCount") == len(objects)
                and all(type(row) is dict and type(row.get("Key")) is str for row in objects))
        rows = sorted(objects, key=lambda row: row["Key"])
        entries = []
        for i, row in enumerate(rows):
            key = prefix + f"{i:08d}.json"
            size, etag = row.get("Size"), row.get("ETag")
            require(row["Key"] == key and type(size) is int and 0 < size <= _MAX_OBJECT
                    and type(etag) is str and bool(re.fullmatch(r'"[a-f0-9]{32}"', etag)))
            entries.append((key, size, etag))
        return tuple(entries)

    def _read(self, key, size, etag, *, deadline=None):
        if deadline is not None:
            _require_client_budget(self.s3, deadline)
        response = self.s3.get_object(Bucket=self.bucket, Key=key, IfMatch=etag)
        body = response["Body"]
        try:
            require(response.get("ETag") == etag and response.get("ContentLength") == size)
            if deadline is not None:
                _require_client_budget(self.s3, deadline)
            raw = body.read(size + 1)
            require(type(raw) is bytes and len(raw) == size)
            if deadline is not None:
                _require_client_budget(self.s3, deadline)
            require(body.read(1) == b"")
            return raw
        finally:
            body.close()

    def observe_authenticated_journal(self, request: bytes, *, deadline: float | None = None) -> AuthenticatedJournalObservation:
        observation, _ = self._observe(request, deadline=deadline)
        return observation

    def inspect_append_capacity(
        self, request: bytes, *, required_slots: int, deadline: float | None = None,
    ) -> JournalAppendCapacity:
        """Check capacity from the same authenticated scan, without writing.

        The caller supplies the number of appends its existing authority
        requires. Timed reads do not establish write timing or grant custody.
        """
        _, capacity = self._inspect_append_capacity(
            request, required_slots=required_slots, deadline=deadline,
        )
        return capacity

    def observe_authenticated_journal_for_append(
        self, request: bytes, *, required_slots: int, deadline: float | None = None,
    ) -> AuthenticatedJournalObservation:
        """Opt-in journal callback for a *new* qualification preflight only.

        Use this as the protected inspector's observation callback when
        the next operation needs new records. Read-only recovery must
        continue to use observe_authenticated_journal, even if full.
        The check does not reserve any space or authorize an append.
        """
        observation, capacity = self._inspect_append_capacity(
            request, required_slots=required_slots, deadline=deadline,
        )
        require(capacity.has_capacity)
        return observation

    def _inspect_append_capacity(
        self, request: bytes, *, required_slots: int, deadline: float | None,
    ) -> tuple[AuthenticatedJournalObservation, JournalAppendCapacity]:
        require(type(required_slots) is int and 0 < required_slots < _MAX_RECORDS)
        started = monotonic()
        observation, count = self._observe(request, deadline=deadline)
        elapsed_ms = ceil((monotonic() - started) * 1000)
        now = datetime.now(UTC)
        expires_at = observation.expires_at
        if deadline is not None:
            remaining = deadline - monotonic()
            require(remaining > 0)
            expires_at = min(expires_at, now + timedelta(seconds=remaining))
        require(now < expires_at)
        capacity = JournalAppendCapacity(
            authenticated_records=count,
            free_slots=_MAX_RECORDS - count,
            required_slots=required_slots,
            read_elapsed_ms=elapsed_ms,
            expires_at=expires_at,
        )
        return observation, capacity

    def _observe(
        self, request: bytes, *, deadline: float | None,
    ) -> tuple[AuthenticatedJournalObservation, int]:
        start = datetime.now(UTC)
        expiry = start + timedelta(seconds=_OBSERVATION_SECONDS)
        own_deadline = monotonic() + _OBSERVATION_SECONDS
        deadline = own_deadline if deadline is None else min(own_deadline, deadline)
        require(type(request) is bytes and 0 < len(request) <= 2048)
        prefix = self._prefix()
        entries = self._listing(prefix, deadline=deadline)
        previous = None
        recorded = None
        state = None
        for i, (key, size, etag) in enumerate(entries):
            require(datetime.now(UTC) < expiry)
            raw = self._read(key, size, etag, deadline=deadline)
            require(monotonic() < deadline)
            current_digest = c.digest(raw)
            if i == 0:
                require(current_digest == self.genesis_sha256)
            event = self.authenticate_record(raw)
            require(type(event) is q.VerifiedEvent and event.principal == self.journal_principal
                    and type(event.recorded_at) is datetime and event.recorded_at.tzinfo is UTC
                    and (recorded is None or event.recorded_at >= recorded)
                    and event.recorded_at <= datetime.now(UTC)
                    and type(event.claims) is dict and set(event.claims) == _FIELDS)
            a = event.claims
            require(a["purpose"] == _PURPOSE and a["journal_id"] == self.journal_id
                    and a["release_root"] == self.release_root and type(a["sequence"]) is int
                    and a["sequence"] == i and a["previous_sha256"] == previous
                    and type(a["primary_uuid"]) is str and str(UUID(a["primary_uuid"])) == a["primary_uuid"]
                    and all(c.identifier(a[k]) for k in (
                        "restore_generation_sha256", "claims_sha256", "withdrawals_sha256")))
            state = HistoryState(a["primary_uuid"], a["restore_generation_sha256"],
                                 a["claims_sha256"], a["withdrawals_sha256"])
            previous, recorded = current_digest, event.recorded_at
        require(type(state) is HistoryState and self._listing(prefix, deadline=deadline) == entries)
        observed = datetime.now(UTC)
        require(observed < expiry and monotonic() < deadline)
        return AuthenticatedJournalObservation(
            self.journal_id, c.digest(request), observed, expiry, state,
        ), len(entries)
