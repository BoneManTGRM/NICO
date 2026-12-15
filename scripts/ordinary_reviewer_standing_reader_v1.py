"""Read current, signed reviewer standing from the existing private NICO host.

No issuer, identity, credential, or route is provisioned here. A reviewed
release may select this reader only after custody authenticates the publisher
and verifies that either logout or revocation withdraws the live record.
"""
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import stat
from time import time

from scripts.ordinary_architecture_review import _encode
from scripts.ordinary_reviewer_binding_v1 import _identifier

_STANDING = Path("/run/nico/ordinary-review/live-standing.v1")
_PREFIX = b"nico.ordinary-review.authoritative-standing.v1\0"
_MAX_BYTES = 4096
_MAX_AGE = 15
_FIELDS = {
    "issuer", "owner", "owner_session", "reviewer", "reviewer_session",
    "operator_session_sha256", "issued_epoch", "fresh_until_epoch", "session_expires_epoch",
}
_NAMES = ("issuer", "owner", "owner_session", "reviewer", "reviewer_session")


@dataclass(frozen=True, slots=True, repr=False)
class PrivateReviewerStanding:
    """An authoritative read of two named sessions, not a request assertion."""

    issuer: str
    owner: str
    owner_session: str
    reviewer: str
    reviewer_session: str
    operator_session_sha256: bytes
    expires_at: datetime

    def __reduce_ex__(self, protocol):
        raise TypeError("private_reviewer_standing_not_serializable")


def host_standing_reader(*, issuer: str, verification_key: bytes):
    """Return the release-owned verifier; the key never comes from a request or file."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if (not _identifier(issuer) or type(verification_key) is not bytes
            or len(verification_key) != 32 or not any(verification_key)):
        raise ValueError("ordinary_standing_issuer_pin_required")
    verifier = Ed25519PublicKey.from_public_bytes(verification_key)

    def resolve(operator_session_sha256: bytes) -> PrivateReviewerStanding | None:
        try:
            if type(operator_session_sha256) is not bytes or len(operator_session_sha256) != 32:
                return None
            if _STANDING.resolve(strict=True) != _STANDING:
                return None
            fd = os.open(_STANDING, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(fd)
                if (not stat.S_ISREG(opened.st_mode) or opened.st_uid not in (0, os.geteuid())
                        or opened.st_mode & 0o077 or not 64 < opened.st_size <= _MAX_BYTES):
                    return None
                packed = stream.read(_MAX_BYTES + 1)
            if len(packed) != opened.st_size:
                return None
            signature, body = packed[:64], packed[64:]
            verifier.verify(signature, _PREFIX + body)
            data = json.loads(body)
            if (type(data) is not dict or set(data) != _FIELDS or _encode(data) != body
                    or not all(_identifier(data[key]) for key in _NAMES)
                    or data["issuer"] != issuer
                    or data["owner"].casefold() == data["reviewer"].casefold()
                    or data["owner_session"].casefold() == data["reviewer_session"].casefold()
                    or type(data["operator_session_sha256"]) is not str
                    or not secrets.compare_digest(data["operator_session_sha256"], operator_session_sha256.hex())):
                return None
            issued, fresh, expiry = (data[k] for k in ("issued_epoch", "fresh_until_epoch", "session_expires_epoch"))
            if (any(type(value) is not int for value in (issued, fresh, expiry))
                    or not 0 < fresh - issued <= _MAX_AGE or fresh > expiry):
                return None
            current = _STANDING.stat(follow_symlinks=False)
            if (not os.path.samestat(opened, current) or current.st_ctime_ns != opened.st_ctime_ns
                    or not issued <= time() < fresh):
                return None
            return PrivateReviewerStanding(
                issuer=issuer, owner=data["owner"], owner_session=data["owner_session"],
                reviewer=data["reviewer"], reviewer_session=data["reviewer_session"],
                operator_session_sha256=operator_session_sha256, expires_at=datetime.fromtimestamp(expiry, UTC),
            )
        except Exception:
            # No source bytes, issuer errors, identity, or credentials escape.
            return None

    return resolve
