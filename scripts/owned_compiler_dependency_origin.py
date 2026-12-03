"""Join independently verified compiler reads to the exact NICO npm archive index.

This only checks origin and limits. A protected full-vs-reduced observation
and immutable installed closure are still required. Do not use this module
to certify a selected set of paths that came from a requester or archive.
"""
from hashlib import sha256
from hmac import compare_digest
import json
import re
from collections.abc import Mapping

_INDEX = "6e418df4f155bffc7ac04943fd62cc598ac3a8dda8bb868ade05cd7ff2caa4d4"
_TARGET = "faaa10b037eb58e4175561b96dadf0d929764df4"
_LOCK = "7a4616bbd023f531925ec77f63614c80dc7e94c3"
_SCHEMA = "nico.locked-package-origin-index.v1"
_SHA = re.compile(r"[a-f0-9]{64}")
_BUDGET = 32 * 1024 * 1024
_MEMBER = 8 * 1024 * 1024
_COUNT = 4096
_VIRTUAL_PREFIX = "/project/apps/web/node_modules/"


def _missing():
    return ValueError("owned_compiler_dependency_origin_unverified")


def verify_dependency_origin(*, origin_index: bytes, installed_mount: Mapping[str, bytes],
                             approved_mount_pins: Mapping[str, str],
                             approved_virtual_reads: Mapping[str, str],
                             other_mount_bytes: int) -> tuple[tuple[str, str], ...]:
    """Verify the approved mount and its observed reads; lookup-only files are allowed."""
    if (type(origin_index) is not bytes or not 0 < len(origin_index) <= 4 * 1024 * 1024
            or not compare_digest(sha256(origin_index).hexdigest(), _INDEX)):
        raise _missing()
    index = json.loads(origin_index)
    members = index.get("members")
    if (index.get("schema") != _SCHEMA or index.get("target_commit") != _TARGET
            or index.get("lock_git_blob") != _LOCK or not isinstance(members, dict)
            or len(members) != 10523 or index.get("archive_count") != 35):
        raise _missing()
    if (not isinstance(installed_mount, Mapping) or not isinstance(approved_virtual_reads, Mapping)
            or not isinstance(approved_mount_pins, Mapping)
            or not 0 < len(approved_virtual_reads) <= len(installed_mount) <= _COUNT
            or len(installed_mount) != len(approved_mount_pins)
            or type(other_mount_bytes) is not int or not 0 <= other_mount_bytes < _BUDGET):
        raise _missing()
    verified = []
    total = other_mount_bytes
    for relative, raw in installed_mount.items():
        if (not isinstance(relative, str) or not 0 < len(relative) < 1024 or not relative.isascii()
                or re.search(r"[\x00-\x1f\\]", relative)
                or any(p in ("", ".", "..", ".bin") for p in relative.split("/"))
                or type(raw) is not bytes or not 0 < len(raw) <= _MEMBER):
            raise _missing()
        name = "node_modules/" + relative
        expected = members.get(name)
        approved = approved_mount_pins.get(relative)
        actual = sha256(raw).hexdigest()
        if (not isinstance(expected, list) or len(expected) != 3 or expected[0] != len(raw)
                or not isinstance(expected[1], str) or not _SHA.fullmatch(expected[1])
                or not isinstance(expected[2], str) or not name.startswith(expected[2] + "/")
                or not isinstance(approved, str) or not _SHA.fullmatch(approved)
                or not compare_digest(actual, expected[1]) or not compare_digest(actual, approved)):
            raise _missing()
        total += len(raw)
        if total > _BUDGET:
            raise _missing()
        verified.append((relative, actual))
    by_path = {_VIRTUAL_PREFIX + relative: digest for relative, digest in verified}
    for path, digest in approved_virtual_reads.items():
        expected = by_path.get(path)
        if (expected is None or not isinstance(digest, str) or not _SHA.fullmatch(digest)
                or not compare_digest(expected, digest)):
            raise _missing()
    return tuple(sorted(verified))
