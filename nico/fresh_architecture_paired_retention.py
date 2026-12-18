"""Default-off readback guard for both fresh Architecture custody locks.

This implementation supports non-expiring rules only; an approved finite
retention policy needs a separately verified, durable retirement boundary.
The hosting authority must pin the bucket identity and call the private,
authenticated Cloudflare lock GET for that exact scope. This file never
configures a bucket, issues credentials or writes evidence.
"""

from collections.abc import Callable
from dataclasses import dataclass
import re
from time import monotonic, time

from .fresh_architecture_retention_readback import _digest, _rules


@dataclass(frozen=True, repr=False)
class LockPins:
    namespace: str
    archive_scope_sha256: str
    journal_rule_id: str
    attempt_rule_id: str
    expected_pair_sha256: str
    expires_epoch: int
    # Returns the authenticated scope digest and complete live rules envelope.
    # Must not be driven by requester input or by the restore-capable worker.
    read_exact_bucket: Callable[[], tuple[str, dict]]


_PINS: LockPins | None = None


def _require(ok):
    if not ok:
        raise PermissionError("fresh-archive-paired-retention-denied")


def _hex(value):
    return (type(value) is str and bool(value.strip("0"))
            and re.fullmatch(r"[a-f0-9]{64}", value) is not None)


def _pair(pins):
    _require(type(pins) is LockPins and type(pins.namespace) is str
             and re.fullmatch(r"fresh-architecture-[a-f0-9]{32}", pins.namespace) is not None
             and _hex(pins.archive_scope_sha256) and _hex(pins.expected_pair_sha256)
             and type(pins.expires_epoch) is int and time() < pins.expires_epoch
             and all(type(r) is str and bool(r) for r in (pins.journal_rule_id, pins.attempt_rule_id))
             and pins.journal_rule_id != pins.attempt_rule_id)
    pref = (f"nico/fresh-architecture/{pins.namespace}/",
            f"nico/fresh-architecture-attempts/{pins.namespace}/")
    ids = (pins.journal_rule_id, pins.attempt_rule_id)
    started = monotonic()
    scope, response = pins.read_exact_bucket()
    _require(monotonic() - started <= 30 and type(scope) is str and scope == pins.archive_scope_sha256
             and time() < pins.expires_epoch)
    rules = _rules(response)
    expected = [{"id": i, "enabled": True, "condition": {"type": "Indefinite"}, "prefix": p}
                for i, p in zip(ids, pref)]
    _require(all(rules.get(i) == v for i, v in zip(ids, expected)))
    # Reject an enabled ancestor or descendant lock affecting either scope.
    # Exact pair does not imply that unrelated retained history is modified.
    _require(not any(r["enabled"] and any(p.startswith(r["prefix"]) or r["prefix"].startswith(p)
                                          for p in pref)
                     for i, r in rules.items() if i not in ids))
    receipt = _digest({"kind": "nico-fresh-archive-paired-retention-v1",
                       "namespace": pins.namespace, "archive_scope_sha256": scope,
                       "journal_rule": expected[0], "attempt_rule": expected[1]})
    _require(receipt == pins.expected_pair_sha256 and time() < pins.expires_epoch)
    return receipt


def require_paired_retention(namespace, archive_scope_sha256, retention_sha256):
    """Return the pinned receipt only while both exact protections are effective."""
    pins = _PINS
    _require(type(pins) is LockPins and pins.namespace == namespace
             and pins.archive_scope_sha256 == archive_scope_sha256
             and pins.expected_pair_sha256 == retention_sha256)
    receipt = _pair(pins)
    _require(_PINS is pins)
    return receipt
