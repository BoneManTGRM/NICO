"""Private prospective Architecture freeze signer. Inert without host pins.

No key generation, storage, network, legacy event support, or score authority.
Trusted enrollment must establish actual signer/owner/witness separation; three
different public keys alone do not establish independent control.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from time import time
from typing import Callable

_RECORD = b"NICO:fresh-architecture:freeze:v1\0"
_OWNER = b"NICO:fresh-architecture:owner-authorization:v1\0"
_WITNESS = b"NICO:fresh-architecture:history-and-cohort:v1\0"
_REPO = "BoneManTGRM/NICO"
_HASHES = {"policy_sha256", "case_manifest_sha256", "cohort_sha256", "history_head_sha256",
           "restore_generation_sha256", "reader_a_sha256", "reader_b_sha256"}
_WINDOW = 300


@dataclass(frozen=True, repr=False)
class HostPins:
    namespace: str
    policy_sha256: str
    sealed_cohort_commitment: str
    owner_public: bytes
    witness_public: bytes
    signer_public: bytes
    sign: Callable[[bytes], bytes]


_HOST_PINS: HostPins | None = None


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def _require(ok):
    if not ok:
        raise ValueError("fresh-freeze-denied")


def _hex(value, width):
    return (type(value) is str and bool(re.fullmatch(f"[a-f0-9]{{{width}}}", value))
            and bool(value.strip("0")))


def _object(raw, fields):
    _require(type(raw) is bytes and 0 < len(raw) <= 16384)
    obj = json.loads(raw)
    _require(type(obj) is dict and obj.keys() == fields and canonical(obj) == raw)
    return obj


def _verify(key, sig, payload):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _require(type(sig) is bytes and len(sig) == 64)
    Ed25519PublicKey.from_public_bytes(key).verify(sig, payload)


def _interval(doc, now):
    return (type(doc["issued"]) is int and type(doc["expires"]) is int
            and 0 < doc["issued"] <= now < doc["expires"] <= doc["issued"] + _WINDOW)


def _issue(pins, raw, owner_raw, owner_sig, history_raw, history_sig):
    if type(pins) is not HostPins:
        raise PermissionError("fresh-freeze-signer-disabled")
    from cryptography.exceptions import InvalidSignature

    try:
        keys = (pins.owner_public, pins.witness_public, pins.signer_public)
        _require(all(type(k) is bytes and len(k) == 32 and any(k) for k in keys)
                 and len(set(keys)) == 3 and callable(pins.sign)
                 and type(pins.namespace) is str
                 and re.fullmatch(r"fresh-architecture-[a-f0-9]{32}", pins.namespace)
                 and _hex(pins.policy_sha256, 64) and _hex(pins.sealed_cohort_commitment, 64))
        now = int(time())
        record = _object(raw, _HASHES | {"kind", "repository", "namespace", "commit_sha", "tree_sha"})
        _require(record["kind"] == "fresh-architecture-freeze-v1" and record["repository"] == _REPO
                 and record["namespace"] == pins.namespace and record["policy_sha256"] == pins.policy_sha256
                 and record["cohort_sha256"] != pins.sealed_cohort_commitment
                 and record["reader_a_sha256"] != record["reader_b_sha256"]
                 and all(_hex(record[k], 64) for k in _HASHES)
                 and all(_hex(record[k], 40) for k in ("commit_sha", "tree_sha")))
        digest = sha256(raw).hexdigest()
        owner = _object(owner_raw, {"namespace", "record_sha256", "issued", "expires"})
        witness = _object(history_raw, {
            "namespace", "record_sha256", "sealed_cohort_commitment", "disjoint",
            "history_head_sha256", "restore_generation_sha256", "issued", "expires",
        })
        _require(owner["namespace"] == witness["namespace"] == pins.namespace
                 and owner["record_sha256"] == witness["record_sha256"] == digest
                 and witness["sealed_cohort_commitment"] == pins.sealed_cohort_commitment
                 and witness["disjoint"] is True
                 and witness["history_head_sha256"] == record["history_head_sha256"]
                 and witness["restore_generation_sha256"] == record["restore_generation_sha256"]
                 and _interval(owner, now) and _interval(witness, now))
        _verify(pins.owner_public, owner_sig, _OWNER + owner_raw)
        _verify(pins.witness_public, history_sig, _WITNESS + history_raw)
        envelope = canonical({
            "kind": "fresh-architecture-freeze-event-v1", "record_sha256": digest,
            "namespace": pins.namespace, "issued": now,
            "expires": min(owner["expires"], witness["expires"]),
            "owner_envelope_sha256": sha256(owner_raw + owner_sig).hexdigest(),
            "witness_envelope_sha256": sha256(history_raw + history_sig).hexdigest(),
        })
        _require(int(time()) < min(owner["expires"], witness["expires"]))
        sig = pins.sign(_RECORD + envelope)
        _verify(pins.signer_public, sig, _RECORD + envelope)
        _require(int(time()) < min(owner["expires"], witness["expires"]))
        return envelope, sig
    except (InvalidSignature, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise PermissionError("fresh-freeze-denied") from None


def sign_fresh_freeze(raw, owner_raw, owner_sig, history_raw, history_sig):
    """Host-only boundary; result still needs trusted archival and verification."""
    return _issue(_HOST_PINS, raw, owner_raw, owner_sig, history_raw, history_sig)
