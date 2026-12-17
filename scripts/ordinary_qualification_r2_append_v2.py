"""Private create-only transport for an already commissioned journal.

Never creates a genesis, signs a record, interprets grant authority, opens
sealed data, or configures R2. No binding by default. The caller must hold the
protected operation lock, prove current retention and authorize the exact signed
bytes through a separately established custody authority.
"""
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico.ordinary_review_sessions_v1 import require
from scripts.ordinary_qualification_history_inspector_v2 import HistoryState
from scripts.ordinary_qualification_r2_history_v2 import (
    R2JournalReader, _FIELDS, _MAX_OBJECT, _MAX_RECORDS, _PURPOSE,
)


def _require_single_sdk_attempt(client):
    # Count the initial request, not only retries. Reject unset/default
    # values rather than relying on process or SDK retry configuration.
    config = getattr(getattr(client, "meta", None), "config", None)
    retries = getattr(config, "retries", None)
    require(type(retries) is dict)
    attempts = retries.get("total_max_attempts")
    require(type(attempts) is int and attempts == 1)


@dataclass(frozen=True, slots=True, repr=False)
class R2ExistingJournalAppend:
    reader: R2JournalReader
    writer_client: object
    # Raises on an absent or expired commissioning/retention/operation
    # authorization. The request digest and bytes digest are separate pins.
    require_write_authority: Callable[[str, str, str], None]

    def append_existing(self, *, request: bytes, previous_sha256: str,
                        signed_record: bytes) -> str:
        """Return committed, observed_existing, or fail. Never retry a write.

        observed_existing is recovery evidence only, not permission to disclose
        or a new single-use claim. The caller must perform its own guarded read.
        """
        require(type(self.reader) is R2JournalReader
                and self.writer_client is not self.reader.s3
                and self.writer_client.meta.endpoint_url == self.reader.endpoint
                and type(request) is bytes and 0 < len(request) <= 2048
                and type(signed_record) is bytes and 0 < len(signed_record) <= _MAX_OBJECT
                and c.identifier(previous_sha256))
        _require_single_sdk_attempt(self.writer_client)
        prefix = self.reader._prefix()
        before = self.reader._listing(prefix)
        require(0 < len(before) < _MAX_RECORDS)
        observed = self.reader.observe_authenticated_journal(request)
        require(self.reader._listing(prefix) == before
                and observed.request_sha256 == c.digest(request))
        previous_raw = self.reader._read(*before[-1])
        require(c.digest(previous_raw) == previous_sha256)
        previous_event = self.reader.authenticate_record(previous_raw)
        require(type(previous_event) is q.VerifiedEvent
                and previous_event.principal == self.reader.journal_principal
                and type(previous_event.recorded_at) is datetime
                and previous_event.recorded_at.tzinfo is UTC)
        event = self.reader.authenticate_record(signed_record)
        require(type(event) is q.VerifiedEvent and event.principal == self.reader.journal_principal
                and type(event.recorded_at) is datetime and event.recorded_at.tzinfo is UTC
                and type(event.claims) is dict and set(event.claims) == _FIELDS
                and type(observed.state) is HistoryState)
        a = event.claims
        require(a["purpose"] == _PURPOSE and a["journal_id"] == self.reader.journal_id
                and a["release_root"] == self.reader.release_root
                and type(a["sequence"]) is int and a["sequence"] == len(before)
                and a["previous_sha256"] == previous_sha256
                and a["primary_uuid"] == observed.state.primary_uuid
                and a["restore_generation_sha256"] == observed.state.restore_generation_sha256
                and c.identifier(a["claims_sha256"]) and c.identifier(a["withdrawals_sha256"]))
        key = prefix + f"{len(before):08d}.json"
        digest = c.digest(signed_record)
        self.require_write_authority(observed.request_sha256, previous_sha256, digest)
        _require_single_sdk_attempt(self.writer_client)
        require(previous_event.recorded_at <= event.recorded_at <= datetime.now(UTC) < observed.expires_at)
        acknowledged = False
        try:
            response = self.writer_client.put_object(
                Bucket=self.reader.bucket, Key=key, Body=signed_record,
                ContentType="application/json", IfNoneMatch="*",
            )
            acknowledged = response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 200
        except Exception:
            # A lock conflict or lost response does not prove what was written.
            # Continue only with independent exact readback; never retry.
            pass
        after = self.reader._listing(prefix)
        require(len(after) == len(before) + 1 and after[:-1] == before
                and after[-1][0] == key and self.reader._read(*after[-1]) == signed_record)
        if acknowledged:
            return "committed"
        return "observed_existing"
