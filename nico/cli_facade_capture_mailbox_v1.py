"""Private, process-local CLI capture handoff. No stage integration or writes.

Accept inputs only from the protected capture callback, never a proposal from
a payload. The parent must still revalidate the canonical claim and perform
its normal stage CAS. This channel cannot grant approval or affect a score.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from hmac import compare_digest
from math import isfinite
import re
from threading import Lock
import time

from nico import cli_facade_capture_proposal_v1 as capture
from nico.ordinary_requester_capture_lease_v1 import (
    OrdinaryCaptureLease, OrdinaryCaptureWorkerClaim, _exact_snapshot, _owns_claim,
    current_ordinary_capture_claim,
)

_DIGEST = re.compile(r"[0-9a-f]{64}")
_LOCAL = object()


class _LocalOnly:
    __slots__ = ()

    def __reduce_ex__(self, protocol):
        raise TypeError("cli_facade_handoff_not_serializable")

    def __reduce__(self):
        raise TypeError("cli_facade_handoff_not_serializable")


def _matches(item, lease):
    binding = lease.binding
    expected = (binding.run_id, binding.repository, binding.commit_sha,
                binding.snapshot_tree_sha, binding.customer_id, binding.project_id,
                lease.snapshot_id)
    return (type(item) is capture._Capture and item._authority is capture._TOKEN
            and type(item.scope) is tuple and item.scope == expected
            and item.ledger_id == binding.evidence_ledger_id
            and type(item.parent_revision) is int and item.parent_revision == lease.revision
            and type(item.parent_integrity_sha256) is str
            and compare_digest(item.parent_integrity_sha256, lease.integrity)
            and all(type(x) is str and _DIGEST.fullmatch(x)
                    for x in (item.receipt_sha256, item.readback_sha256)))


class CliFacadeProposal(_LocalOnly):
    """Opaque result, usable only by the exact originating lease owner."""

    __slots__ = ("_lease", "_capture", "_deadline")

    def __init__(self, lease: OrdinaryCaptureLease, item: capture._Capture, deadline: float, *, authority):
        if authority is not _LOCAL or not _matches(item, lease):
            raise TypeError("cli_facade_invalid_internal_proposal")
        object.__setattr__(self, "_lease", lease)
        object.__setattr__(self, "_capture", item)
        object.__setattr__(self, "_deadline", deadline)

    def __setattr__(self, key, value):
        raise AttributeError("immutable_cli_facade_proposal")

    def __delattr__(self, key):
        raise AttributeError("immutable_cli_facade_proposal")

    def for_commit(self, *, parent, snapshot, result):
        capture_item = self.for_parent(self._lease)
        if capture_item is None or not _owns_claim(
            parent, ticket_id=self._lease.ticket_id, binding=self._lease.binding,
        ):
            return None
        return capture.projection_for_parent_commit(
            capture_item, parent=parent, snapshot=snapshot, result=result,
            ledger_id=self._lease.binding.evidence_ledger_id,
        )

    def for_parent(self, lease: OrdinaryCaptureLease) -> capture._Capture | None:
        if (lease is self._lease and time.monotonic() < self._deadline
                and _matches(self._capture, lease)):
            return self._capture
        return None


def _owned(worker, lease):
    try:
        if (type(worker) is not OrdinaryCaptureWorkerClaim or worker.lease is not lease
                or current_ordinary_capture_claim() is not worker
                or worker.worker_ticket_id != lease.ticket_id or not isfinite(worker.existing_deadline)):
            return False
        claim = worker.canonical_claim
        return (type(claim["revision"]) is int and claim["revision"] == lease.revision
                and compare_digest(claim["integrity_sha256"], lease.integrity)
                and _owns_claim(claim, ticket_id=lease.ticket_id, binding=lease.binding))
    except (KeyError, AttributeError, ValueError, TypeError, OverflowError):
        return False


class CliFacadeMailbox(_LocalOnly):
    """One worker, one scope, one offer, one drain. A duplicate voids both."""

    __slots__ = ("_lease", "_lock", "_worker", "_offered", "_sealed", "_closed", "_value")

    def __init__(self, lease: OrdinaryCaptureLease):
        if type(lease) is not OrdinaryCaptureLease:
            raise TypeError("cli_facade_lease_required")
        self._lease = lease
        self._lock = Lock()
        self._worker = None
        self._offered = False
        self._sealed = False
        self._closed = False
        self._value = None

    def _begin(self, worker):
        with self._lock:
            if self._closed or not _owned(worker, self._lease):
                return False
            if self._worker is not None:
                self._closed = True
                self._value = None
                return False
            self._worker = worker
            return True

    def _offer(self, worker, *, snapshot, protected_profile, receipt):
        with self._lock:
            if (self._closed or self._sealed or self._worker is not worker or _BOX.get() is not self
                    or not _owned(worker, self._lease)):
                return
            if self._offered:
                self._closed = True
                self._value = None
                return
            self._offered = True
        # Readers run outside the lock: timeouts and duplicate offers win.
        lease = self._lease
        try:
            if not _exact_snapshot(snapshot, lease.binding, lease.snapshot_id):
                return
            item = capture.propose_at_capture(
                snapshot=snapshot, protected_profile=protected_profile,
                receipt=receipt, ledger_id=lease.binding.evidence_ledger_id,
                parent=worker.canonical_claim,
            )
            if not _matches(item, lease):
                return
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            return
        with self._lock:
            if not self._closed and not self._sealed and _BOX.get() is self and _owned(worker, lease):
                self._value = CliFacadeProposal(lease, item, worker.existing_deadline, authority=_LOCAL)

    def _seal(self, worker):
        with self._lock:
            if self._closed or self._worker is not worker:
                return
            if not _owned(worker, self._lease):
                self._value = None
            self._sealed = True

    def finish(self) -> CliFacadeProposal | None:
        with self._lock:
            value, self._value = self._value, None
            worker, self._worker = self._worker, None
            closed, self._closed = self._closed, True
            if (closed or not self._sealed or worker is None or value is None
                    or value.for_parent(self._lease) is None):
                return None
            return value


_BOX: ContextVar[CliFacadeMailbox | None] = ContextVar("nico_cli_facade_mailbox", default=None)


@contextmanager
def scoped_cli_facade_mailbox(mailbox: CliFacadeMailbox):
    worker = current_ordinary_capture_claim()
    active = type(mailbox) is CliFacadeMailbox and mailbox._begin(worker)
    token = _BOX.set(mailbox if active else None)
    try:
        yield
    except BaseException:
        if active:
            mailbox.finish()  # discard the result of a failed executor
        raise
    else:
        if active:
            mailbox._seal(worker)
    finally:
        _BOX.reset(token)


def current_cli_facade_recorder():
    box, worker = _BOX.get(), current_ordinary_capture_claim()
    if box is None or box._worker is not worker or not _owned(worker, box._lease):
        return None

    def record(*, snapshot, protected_profile, receipt):
        box._offer(worker, snapshot=snapshot, protected_profile=protected_profile, receipt=receipt)

    return record
