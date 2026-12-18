"""Inert one-attempt claim adapter for a fresh Architecture archive.

The claim lives outside both the restored database and the journal listing.
The host must independently pin a retained private scope and supply a
non-retrying, authenticated R2 PutObject transport for the exact claim key.
This module never enrolls credentials, signs, grants access or opens a route.
"""

from collections.abc import Callable
from dataclasses import dataclass
import json
import re
from time import time


from .fresh_architecture_paired_retention import require_paired_retention


@dataclass(frozen=True, repr=False)
class ClaimPins:
    namespace: str
    approved_genesis_sha256: str
    retention_sha256: str
    archive_scope_sha256: str
    expires_epoch: int
    require_retained_claim_scope: Callable[[str, str], None]
    put_once: Callable[[str, bytes, str], int]


_PINS: ClaimPins | None = None


def _require(ok):
    if not ok:
        raise PermissionError("fresh-archive-attempt-denied")


def _digest(value):
    return (type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None
            and bool(value.strip("0")))


def _claim(pins, namespace, genesis_key, digest):
    _require(type(pins) is ClaimPins and type(namespace) is str
             and re.fullmatch(r"fresh-architecture-[0-9a-f]{32}", namespace) is not None
             and namespace == pins.namespace and _digest(digest)
             and digest == pins.approved_genesis_sha256
             and _digest(pins.retention_sha256)
             and type(pins.expires_epoch) is int and time() < pins.expires_epoch)
    _require(type(genesis_key) is str and
             genesis_key == f"nico/fresh-architecture/{namespace}/00000000.json")
    # One fixed claim key per namespace, NOT per digest. A different approved
    # event cannot reset the attempt. It is outside the journal prefix.
    claim_key = f"nico/fresh-architecture-attempts/{namespace}/genesis.json"
    body = json.dumps({
        "kind": "nico-fresh-archive-genesis-attempt-v1",
        "namespace": namespace,
        "genesis_key": genesis_key,
        "approved_genesis_sha256": digest,
        "retention_sha256": pins.retention_sha256,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    pins.require_retained_claim_scope(claim_key, pins.retention_sha256)
    require_paired_retention(namespace, pins.archive_scope_sha256, pins.retention_sha256)
    _require(time() < pins.expires_epoch)
    # Only a definitive successful conditional PutObject lets the current
    # caller continue. Never retry or use a later GET to claim ownership.
    try:
        status = pins.put_once(claim_key, body, "*")
    except Exception:
        raise PermissionError("fresh-archive-attempt-unconfirmed") from None
    _require(type(status) is int and status == 200 and time() < pins.expires_epoch)
    pins.require_retained_claim_scope(claim_key, pins.retention_sha256)
    require_paired_retention(namespace, pins.archive_scope_sha256, pins.retention_sha256)
    _require(time() < pins.expires_epoch)


def claim_write_attempt(namespace, genesis_key, digest):
    """Match the initializer's claim callback; default-deny before enrollment."""
    _claim(_PINS, namespace, genesis_key, digest)
