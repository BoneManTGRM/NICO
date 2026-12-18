"""Disabled commissioning adapter for a distinct fresh Architecture journal.

No cloud client, credential handling, signing, HTTP endpoint, or access grant.
Host enrollment must independently prove scope, retention outside the restore
domain, and a non-retrying conditional writer distinct from the journal reader.
"""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import re
from time import time
from typing import Callable

from .fresh_architecture_paired_retention import require_paired_retention

MAX_BYTES = 16384
MAX_OBSERVATION_AGE = 30


@dataclass(frozen=True, repr=False)
class Observation:
    namespace: str
    retention_sha256: str
    keys: tuple[str, ...]
    body: bytes | None
    observed_epoch: int


@dataclass(frozen=True, repr=False)
class Commission:
    namespace: str
    retention_sha256: str
    approved_genesis_sha256: str
    archive_scope_sha256: str
    bootstrap_public: bytes
    freeze_public: bytes
    expires_epoch: int
    # Both validators raise unless the exact protected lock/authority still holds.
    require_locked_commission: Callable[[], None]
    verify_signed_genesis: Callable[[bytes, str, str], None]
    # Independent reader: complete, untruncated namespace view, fresh and bound.
    observe: Callable[[str], Observation]
    # Atomically burn the exact attempt in independently retained storage.
    # Raise if consumed or unavailable; no worker-local or restore-local counter.
    claim_write_attempt: Callable[[str, str, str], None]
    # One transport attempt for the exact key, using If-None-Match: *.
    create_if_absent_once: Callable[[str, bytes], None]


_COMMISSION: Commission | None = None


def _require(ok):
    if not ok:
        raise PermissionError("fresh-archive-commission-denied")


def _digest(v):
    return type(v) is str and re.fullmatch(r"[a-f0-9]{64}", v) is not None and bool(v.strip("0"))


def _check(pins):
    _require(type(pins) is Commission and type(pins.namespace) is str
             and bool(re.fullmatch(r"fresh-architecture-[a-f0-9]{32}", pins.namespace))
             and _digest(pins.retention_sha256) and _digest(pins.approved_genesis_sha256)
             and type(pins.expires_epoch) is int and int(time()) < pins.expires_epoch
             and pins.observe is not pins.create_if_absent_once)
    pins.require_locked_commission()
    require_paired_retention(pins.namespace, pins.archive_scope_sha256, pins.retention_sha256)


def _observation(pins, key):
    started = int(time())
    obs = pins.observe(key)
    now = int(time())
    _require(type(obs) is Observation and obs.namespace == pins.namespace
             and obs.retention_sha256 == pins.retention_sha256
             and type(obs.observed_epoch) is int and started <= obs.observed_epoch <= now
             and now - started <= MAX_OBSERVATION_AGE and type(obs.keys) is tuple
             and obs.keys in ((), (key,)))
    _check(pins)
    _require(int(time()) - obs.observed_epoch <= MAX_OBSERVATION_AGE)
    return obs



def _verify_bootstrap_record(pins, raw):
    """Reject freeze and legacy types before consulting any archive adapter."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    def canonical(obj):
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                          allow_nan=False).encode("ascii")

    try:
        keys = (pins.bootstrap_public, pins.freeze_public)
        _require(all(type(k) is bytes and len(k) == 32 and any(k) for k in keys)
                 and keys[0] != keys[1] and _digest(pins.archive_scope_sha256))
        wrapped = json.loads(raw)
        _require(type(wrapped) is dict and wrapped.keys() == {"event", "signature_hex"}
                 and canonical(wrapped) == raw)
        event, sig = wrapped["event"], wrapped["signature_hex"]
        _require(type(event) is dict and event.keys() == {
            "kind", "repository", "namespace", "archive_scope_sha256", "retention_sha256",
            "initial_restore_generation_sha256", "commission_authorization_sha256", "issued_epoch",
        } and event["kind"] == "fresh-architecture-archive-genesis-v1"
            and event["repository"] == "BoneManTGRM/NICO" and event["namespace"] == pins.namespace
            and event["archive_scope_sha256"] == pins.archive_scope_sha256
            and event["retention_sha256"] == pins.retention_sha256
            and _digest(event["initial_restore_generation_sha256"])
            and _digest(event["commission_authorization_sha256"])
            and type(event["issued_epoch"]) is int and 0 < event["issued_epoch"] <= int(time())
            and type(sig) is str and bool(re.fullmatch(r"[a-f0-9]{128}", sig)))
        Ed25519PublicKey.from_public_bytes(keys[0]).verify(
            bytes.fromhex(sig), b"NICO:fresh-architecture:archive-genesis:v1\0" + canonical(event)
        )
    except (InvalidSignature, ValueError, TypeError, KeyError, RecursionError):
        raise PermissionError("fresh-archive-genesis-invalid") from None


def _initialize(pins, raw):
    if pins is None:
        raise PermissionError("fresh-archive-commission-disabled")
    _check(pins)
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES
             and compare_digest(sha256(raw).hexdigest(), pins.approved_genesis_sha256))
    # This path is disjoint from existing nico/qualification/ journals.
    key = f"nico/fresh-architecture/{pins.namespace}/00000000.json"
    _verify_bootstrap_record(pins, raw)
    pins.verify_signed_genesis(raw, pins.namespace, pins.retention_sha256)
    before = _observation(pins, key)
    if before.keys:
        _require(type(before.body) is bytes and len(before.body) == len(raw) and compare_digest(before.body, raw))
        return "verified-existing-no-write"
    _require(before.body is None)
    _check(pins)
    pins.claim_write_attempt(pins.namespace, key, pins.approved_genesis_sha256)
    _check(pins)
    # The adapter must not retry. Even if the response is lost, verify with
    # the independent reader rather than attempting another write.
    try:
        pins.create_if_absent_once(key, raw)
    except Exception:
        pass
    after = _observation(pins, key)
    _require(after.keys == (key,) and type(after.body) is bytes
             and len(after.body) == len(raw) and compare_digest(after.body, raw))
    pins.verify_signed_genesis(after.body, pins.namespace, pins.retention_sha256)
    _check(pins)
    return "exact-fresh-genesis-observed"


def initialize_fresh_archive(raw):
    """No public caller or commissioning pins are installed by this file."""
    return _initialize(_COMMISSION, raw)
