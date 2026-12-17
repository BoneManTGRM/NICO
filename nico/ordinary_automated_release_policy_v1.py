"""Authenticate an Ordinary route policy before the automated reviewer sees it.

Apply beside ordinary_automated_release_evidence_v1.py. No trust bootstrap,
keys, environmental reads, CLI, network operations or release authorization.
All injected authorities must be supplied by reviewed code outside PR control.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from time import time
from typing import Callable

from .ordinary_automated_release_evidence_v1 import Identity, Policy

_PURPOSE = "nico.ordinary.automated-release-policy.v1"
_DOMAIN = (_PURPOSE + "\x00").encode("ascii")
_MAX_BYTES = 32768
_MAX_VALIDITY = 7 * 24 * 60 * 60


@dataclass(frozen=True)
class TrustedKey:
    public_key: bytes
    enabled: bool
    valid_from: int
    valid_until: int


@dataclass(frozen=True)
class ProtectedContract:
    identity: Identity
    required: tuple[tuple[str, int], ...]
    ordinary_routes: frozenset[str]
    protected_routes: frozenset[str]
    enforcement_record_sha256: str


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate_policy_field")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("invalid_numeric_constant")


def _matches(value, pred):
    return type(value) is list and all(pred(x) for x in value)


def _text(value):
    return type(value) is str and 0 < len(value) <= 256


def _check_record(value):
    return (type(value) is list and len(value) == 2 and _text(value[0])
            and type(value[1]) is int and value[1] > 0)


def _sha256(value):
    return (type(value) is str and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def approved_policy_reader(
    *,
    read_signed_record: Callable[[], tuple[bytes, str, bytes]],
    read_policy_key: Callable[[str], TrustedKey],
    read_enforced_contract: Callable[[], ProtectedContract],
) -> Callable[[], Policy]:
    """Return a fail-closed reader for Binding.read_approved_policy.

    The key lookup must independently check current release-policy authority
    and revocation for this purpose. The contract read must authenticate the
    exact GitHub protections, routing, and all existing required checks; its
    proof must not be supplied by the candidate or by the signed record.
    No configured readers are supplied by this module.
    """
    def read() -> Policy:
        raw, key_id, signature = read_signed_record()
        if (type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES
                or not _sha256(key_id) or type(signature) is not bytes or len(signature) != 64):
            raise ValueError("invalid_policy_envelope")
        key = read_policy_key(key_id)
        if (key.enabled is not True or type(key.public_key) is not bytes
                or len(key.public_key) != 32 or sha256(key.public_key).hexdigest() != key_id):
            raise ValueError("untrusted_policy_key")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(key.public_key).verify(signature, _DOMAIN + raw)
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_reject_constant)
        if type(obj) is not dict or set(obj) != {
            "purpose", "identity", "issued_at", "expires_at", "required",
            "ordinary_routes", "protected_routes", "enforcement_record_sha256",
        }:
            raise ValueError("invalid_policy_shape")
        if obj["purpose"] != _PURPOSE or not _sha256(obj["enforcement_record_sha256"]):
            raise ValueError("wrong_policy_scope")
        d = obj["identity"]
        if type(d) is not dict or set(d) != {
            "repository", "base", "head", "merge", "tree", "workflow_manifest",
        } or not all(_text(v) for v in d.values()):
            raise ValueError("invalid_release_identity")
        identity = Identity(**d)
        required, ordinary, protected = (obj[k] for k in
                                         ("required", "ordinary_routes", "protected_routes"))
        if (not _matches(required, _check_record) or not required
                or not _matches(ordinary, _text) or not ordinary
                or not _matches(protected, _text) or not protected
                or len(set(x[0] for x in required)) != len(required)
                or len(set(ordinary)) != len(ordinary) or len(set(protected)) != len(protected)
                or set(ordinary) & set(protected)):
            raise ValueError("invalid_route_or_checks")
        expected = ProtectedContract(identity, tuple(sorted(tuple(x) for x in required)),
                                     frozenset(ordinary), frozenset(protected),
                                     obj["enforcement_record_sha256"])
        if read_enforced_contract() != expected:
            raise ValueError("protected_contract_not_current")
        if read_policy_key(key_id) != key:
            raise ValueError("policy_key_changed")
        now = int(time())
        issued, expires = obj["issued_at"], obj["expires_at"]
        if (type(issued) is not int or type(expires) is not int
                or not key.valid_from <= issued <= now < expires <= key.valid_until
                or expires - issued > _MAX_VALIDITY):
            raise ValueError("policy_not_current")
        return Policy(identity, expires, expected.required, expected.ordinary_routes,
                      expected.protected_routes, True, True)

    return read
