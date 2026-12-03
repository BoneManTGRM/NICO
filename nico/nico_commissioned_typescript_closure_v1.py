"""Load a bounded compiler closure from independently vetted byte pins.

The manifest is not a trust origin. Protected orchestration must authenticate
the exact NICO source, locked npm materialization, runtime and generator receipt
before calling. Never infer expected hashes from the mounted files.
"""
import hashlib
import hmac
import os
import re
import stat
from types import MappingProxyType

from nico.nico_typescript_confined_bridge_v1 import MAX_INPUT_MEMBER_BYTES

MAX_CLOSURE_BYTES = 32 * 1024 * 1024
MAX_CLOSURE_FILES = 4096
_SEGMENT = re.compile(r"[A-Za-z0-9_.@+-]+")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def _immutable(info):
    return info.st_uid == 0 and not (info.st_mode & 0o222)


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read(root_fd, path, expected, remaining):
    parts = path.split("/")
    if not parts or any(part in (".", "..") or not _SEGMENT.fullmatch(part) for part in parts):
        raise ValueError("invalid_closure_path")
    fd = os.dup(root_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or not _immutable(info):
            raise ValueError("untrusted_closure_root")
        for part in parts[:-1]:
            next_fd = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = next_fd
            if not _immutable(os.fstat(fd)):
                raise ValueError("mutable_closure_directory")
        member = os.open(parts[-1], _FILE, dir_fd=fd)
        with os.fdopen(member, "rb") as handle:
            before = os.fstat(handle.fileno())
            if (not stat.S_ISREG(before.st_mode) or not _immutable(before)
                    or before.st_nlink != 1
                    or not 0 < before.st_size <= min(remaining, MAX_INPUT_MEMBER_BYTES)):
                raise ValueError("invalid_closure_member")
            data = handle.read(before.st_size + 1)
            after = os.fstat(handle.fileno())
            if (len(data) != before.st_size or _signature(before) != _signature(after)
                    or not hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected)):
                raise ValueError("unverified_closure_member")
            return data
    finally:
        os.close(fd)


def load_vetted_mounts(*, dependency_fd, compiler_lib_fd, dependency_pins, compiler_lib_pins):
    """Admit only enumerated, immutable bytes; no project files or package code runs."""
    if os.geteuid() == 0:
        raise ValueError("closure_consumer_must_be_unprivileged")
    total = 0
    count = 0
    mounts = []
    for fd, pins, is_lib in ((dependency_fd, dependency_pins, False),
                             (compiler_lib_fd, compiler_lib_pins, True)):
        if type(pins) is not tuple or not pins or len(pins) > MAX_CLOSURE_FILES - count:
            raise ValueError("invalid_closure_population")
        seen = {}
        for path, digest in pins:
            if (type(path) is not str or len(path) > 512 or path in seen
                    or type(digest) is not str or not _SHA256.fullmatch(digest)
                    or (is_lib and ("/" in path or not path.endswith(".d.ts")))):
                raise ValueError("invalid_closure_pin")
            data = _read(fd, path, digest, MAX_CLOSURE_BYTES - total)
            total += len(data)
            count += 1
            seen[path] = data
        mounts.append(MappingProxyType(seen))
    return tuple(mounts)
