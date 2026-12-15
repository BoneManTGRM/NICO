"""Atomic companion to the private standing reader. No keys or host setup.

The host serializes refresh and withdrawal with both authoritative sessions.
It must also withdraw on transaction failure. A signed file is only one of
the two checks at disclosure, never independent authority for a review.
"""
from collections.abc import Callable
from contextlib import contextmanager
import os
import secrets
import stat
from time import monotonic, time

from scripts import ordinary_reviewer_standing_reader_v1 as reader
from scripts.ordinary_architecture_review import _encode
from scripts.ordinary_reviewer_binding_v1 import _identifier, _utc


def _require(ok):
    if not ok:
        raise PermissionError("private_standing_publication_denied")


@contextmanager
def _directory():
    """Walk the fixed mount without following links or creating directories."""
    path = reader._STANDING
    _require(path.is_absolute() and ".." not in path.parts)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            _require(info.st_uid in (0, os.geteuid()) and not info.st_mode & 0o022)
        yield fd, path.name
    finally:
        os.close(fd)


def _remove(directory, name):
    # Unlink the one fixed entry, never the target of a link.
    try:
        os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        return
    os.fsync(directory)


def _withdraw() -> None:
    """Idempotent under the host lock, including after a failed refresh."""
    try:
        with _directory() as (directory, name):
            _remove(directory, name)
    except FileNotFoundError:
        return
    except Exception:
        raise PermissionError("private_standing_withdrawal_failed") from None


def _private(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid in (0, os.geteuid()) and not info.st_mode & 0o077)


def _replace(directory, name, standing, verification_key, sign):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        _require(_private(current))
    _require(type(standing) is reader.PrivateReviewerStanding)
    names = {key: getattr(standing, key) for key in reader._NAMES}
    digest = standing.operator_session_sha256
    _require(all(_identifier(value) for value in names.values())
             and standing.owner.casefold() != standing.reviewer.casefold()
             and standing.owner_session.casefold() != standing.reviewer_session.casefold()
             and type(digest) is bytes and len(digest) == 32 and any(digest)
             and _utc(standing.expires_at) and standing.expires_at.microsecond == 0)
    resolve = reader.host_standing_reader(issuer=standing.issuer, verification_key=verification_key)
    started = monotonic()
    issued = int(time())
    expiry = int(standing.expires_at.timestamp())
    fresh = min(issued + reader._MAX_AGE, expiry)
    _require(issued < fresh)
    body = _encode({**names, "operator_session_sha256": digest.hex(), "issued_epoch": issued,
                    "fresh_until_epoch": fresh, "session_expires_epoch": expiry})
    _require(64 + len(body) <= reader._MAX_BYTES)
    message = reader._PREFIX + body
    signature = sign(message)
    _require(type(signature) is bytes and len(signature) == 64)
    # Never expose an invalid assertion, even briefly, at the reader's path.
    Ed25519PublicKey.from_public_bytes(verification_key).verify(signature, message)
    packed = signature + body

    def live():
        return issued <= time() < fresh and 0 <= monotonic() - started < fresh - issued

    _require(live())
    temp = ".standing-" + secrets.token_hex(16)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        try:
            os.fchmod(fd, 0o600)
            _require(os.write(fd, packed) == len(packed))
            os.fsync(fd)
            opened = os.fstat(fd)
        finally:
            os.close(fd)
        staged = os.stat(temp, dir_fd=directory, follow_symlinks=False)
        _require(_private(staged) and os.path.samestat(opened, staged) and staged.st_size == len(packed)
                 and opened.st_ctime_ns == staged.st_ctime_ns and live())
        os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        _remove(directory, temp)
    os.fsync(directory)
    _require(resolve(digest) == standing)
    installed = reader._STANDING.stat(follow_symlinks=False)
    _require(_private(installed) and os.path.samestat(opened, installed) and live())


def _publish(standing: reader.PrivateReviewerStanding, *, verification_key: bytes,
             sign: Callable[[bytes], bytes]) -> None:
    """Publish the locked pair or withdraw stale standing on any failed refresh."""
    try:
        with _directory() as (directory, name):
            complete = False
            try:
                _replace(directory, name, standing, verification_key, sign)
                complete = True
            finally:
                if not complete:
                    _remove(directory, name)
    except Exception:
        raise PermissionError("private_standing_publication_denied") from None
