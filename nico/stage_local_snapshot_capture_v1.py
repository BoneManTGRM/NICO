"""Ephemeral exact-source bridge; only trusted acquisition code may call it.

No network, cache lookup, persistence, analyzer call, or authority inference.
Open inside the authorized repository evidence stage worker, never at intake or
render. The gate must independently verify the exact run and acquisition client.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from hmac import compare_digest
import math
import time

from nico.exact_source_python_measurement_v1 import (
    AuthorizedPythonInput, CapturedBlob, RunBinding, TreeMember, NICO,
    SELECTOR_OID, SOURCE_SUFFIXES, _CI_MAX, _LIMITS, _MAX_ENTRIES, _member,
    _identifier, _oid, _role,
)
from nico.snapshot_execution_inputs import raw_input_record


class _MemoryCapture:
    __slots__ = ("binding", "_client", "_deadline", "_members", "_bytes", "_totals",
                 "_selector", "_closed", "_consumed")

    def __init__(self, binding: RunBinding, client: object, deadline: float) -> None:
        self.binding = binding
        self._client = client
        self._deadline = deadline
        self._members: dict[str, TreeMember] = {}
        self._bytes: dict[str, CapturedBlob] = {}
        self._totals: Counter[str] = Counter()
        self._selector: TreeMember | None = None
        self._closed = False
        self._consumed = False

    def __reduce_ex__(self, protocol):
        raise TypeError("acquisition_memory_not_serializable")

    def _open(self) -> bool:
        return not (self._closed or self._consumed) and time.monotonic() < self._deadline

    def close(self) -> None:
        self._closed = True
        self._client = None
        self._bytes.clear()
        self._totals.clear()
        self._members.clear()
        self._selector = None

    def declare_tree(self, *, client: object, repository: str, commit_sha: str, tree_sha: str,
                     complete: bool, entries: Mapping[str, Mapping[str, object]]) -> None:
        """Pass the authoritative tree before any archive path union."""
        if (not self._open() or client is not self._client
                or repository != self.binding.repository or commit_sha != self.binding.commit_sha
                or tree_sha != self.binding.snapshot_tree_sha or complete is not True):
            self.close()
            return
        try:
            selector = self._to_member(".github/workflows/nico-ci.yml", entries[".github/workflows/nico-ci.yml"])
            if not _member(selector, allowed_modes={"100644", "100755"}) or selector.oid != SELECTOR_OID:
                raise ValueError("unverified_ci_policy")
            members = {}
            ci_count = 0
            for path, entry in entries.items():
                if not path.lower().endswith(SOURCE_SUFFIXES) or entry["type"] != "blob":
                    continue
                member = self._to_member(path, entry)
                if not _member(member, allowed_modes={"100644", "100755", "120000"}):
                    raise ValueError("unverified_input_member")
                if path in members or len(members) >= _MAX_ENTRIES or not self._open():
                    raise ValueError("inventory_limit")
                members[path] = member
                ci_count += member.mode != "120000" and _role(path) == "ci_python"
            if not members or ci_count > _CI_MAX or self._selector is not None:
                raise ValueError("inventory_unavailable_or_duplicate")
            self._selector = selector
            self._members = members
        except (KeyError, TypeError, ValueError, AttributeError):
            self.close()

    def has_admitted_tree(self) -> bool:
        """Whether a live capture has accepted this tree and selector."""
        return self._open() and self._selector is not None and bool(self._members)

    @staticmethod
    def _to_member(path: str, entry: Mapping[str, object]) -> TreeMember:
        mode, oid, size = entry["mode"], entry["sha"], entry["size"]
        if entry["type"] != "blob" or type(mode) is not str or type(oid) is not str or type(size) is not int:
            raise ValueError("invalid_tree_blob")
        return TreeMember(path, mode, oid, size)

    def local_overflow_deadline(self, *, client: object) -> float | None:
        if client is self._client and self.has_admitted_tree():
            return self._deadline
        return None

    def local_overflow_candidate(self, *, client: object, path: str, oid: str, size: int):
        """Admit only uncaptured regular Python in this exact active tree."""
        if (not self._open() or client is not self._client or self._selector is None
                or path in self._bytes):
            return None
        item = self._members.get(path)
        if item is None or item.mode == "120000" or oid != item.oid or size != item.size:
            return None
        role = _role(path)
        if role is None:
            return None
        per_file, per_role, _ = _LIMITS[role]
        spare = per_role - self._totals[role]
        if size > min(per_file, spare):
            return None
        return role, spare, self._deadline

    def offer(self, *, client: object, path: str, data: bytes) -> None:
        """Offer bytes already read by this same client; never initiate a read."""
        if not self._open() or client is not self._client or self._selector is None or type(data) is not bytes:
            return
        item = self._members.get(path)
        if item is None or item.mode == "120000" or path in self._bytes or item.size != len(data):
            return
        role = _role(path)
        if role is None:
            return
        per_file, per_role, _ = _LIMITS[role]
        if len(data) > per_file or self._totals[role] + len(data) > per_role:
            return
        if data.startswith((b"version https://git-lfs.github.com/spec/v1\n",
                            b"version https://git-lfs.github.com/spec/v1\r\n")):
            return
        if not compare_digest(raw_input_record(data)["blob_sha"], item.oid):
            return
        if self._open():
            self._bytes[path] = CapturedBlob(path, item.oid, data)
            self._totals[role] += len(data)

    def consume(self, accept: Callable[[AuthorizedPythonInput], None]) -> None:
        """Deliver once synchronously. The caller must release the batch on return."""
        try:
            if self._open() and self._selector is not None and self._bytes:
                self._consumed = True
                accept(AuthorizedPythonInput(
                    self.binding, tuple(self._members.values()), self._selector,
                    tuple(self._bytes.values()),
                ))
        finally:
            self.close()


_ACTIVE: ContextVar[_MemoryCapture | None] = ContextVar("nico_acquired_sources", default=None)


def current_capture() -> _MemoryCapture | None:
    return _ACTIVE.get()


@contextmanager
def capture_for_stage(
    *, verify_authorized_source_stage: Callable[[], RunBinding | None],
    client: object, existing_deadline: float,
) -> Iterator[_MemoryCapture | None]:
    """The app owns the verifier. Booleans or records from HTTP are not authority."""
    binding = verify_authorized_source_stage()
    if (current_capture() is not None or type(binding) is not RunBinding
            or not all(_identifier(getattr(binding, field)) for field in (
                "repository", "run_id", "evidence_ledger_id", "customer_id", "project_id",
            ))
            or binding.repository.casefold() != NICO or not _oid(binding.commit_sha)
            or not _oid(binding.snapshot_tree_sha) or type(existing_deadline) not in {int, float}
            or not math.isfinite(existing_deadline) or existing_deadline <= time.monotonic()):
        token = _ACTIVE.set(None)
        try:
            yield None
        finally:
            _ACTIVE.reset(token)
        return
    capture = _MemoryCapture(binding, client, existing_deadline)
    token = _ACTIVE.set(capture)
    try:
        yield capture
    finally:
        capture.close()
        _ACTIVE.reset(token)
