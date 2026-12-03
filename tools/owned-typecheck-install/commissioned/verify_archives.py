#!/usr/bin/env python3
"""Read-only verification of the two exact ordinary proof producer archives."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
import tarfile

NODE_TAR_SHA256 = "4f2b175a6d53a5c617a80dba2676238a0688cef28c6da4eba35c7d844e66fcfb"
NODE_BINARY_SHA256 = "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
NODE_MEMBER = "node-v24.22.3-linux-x64/bin/node"
NPM_TAR_SHA512 = "x/AIjFIKRllrhcb48dqUNAAZl0ig9+qMuN91RpZo3Cb2+zuibfh+KISl6+kVVyktDz230JKc208UkQwwMqyB+w=="
NPM_MEMBER = "package/bin/npm-cli.js"
CHUNK = 64 * 1024

def require(condition):
    if not condition:
        raise ValueError("producer_archive_not_qualified")

def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

def checked_tar(path, mode, algorithm, expected, limit, inspect):
    require(path.is_absolute() and path.resolve(strict=True) == path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        before = os.fstat(handle.fileno())
        require(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= limit)
        digest = hashlib.new(algorithm)
        total = 0
        for block in iter(lambda: handle.read(CHUNK), b""):
            total += len(block)
            require(total <= before.st_size)
            digest.update(block)
        require(total == before.st_size)
        actual = digest.hexdigest() if algorithm == "sha256" else base64.b64encode(digest.digest()).decode()
        require(hmac.compare_digest(actual, expected))
        handle.seek(0)
        with tarfile.open(fileobj=handle, mode=mode) as archive:
            info = inspect(archive)
        require(signature(before) == signature(os.fstat(handle.fileno())))
        return info

def hash_member(archive, member, limit):
    require(member.isfile() and 0 < member.size <= limit)
    digest = hashlib.sha256()
    count = 0
    with archive.extractfile(member) as stream:
        for block in iter(lambda: stream.read(CHUNK), b""):
            count += len(block)
            require(count <= member.size)
            digest.update(block)
    require(count == member.size)
    return digest.hexdigest()

def node_manifest(archive):
    matches = [x for x in archive if x.name == NODE_MEMBER]
    require(len(matches) == 1)
    digest = hash_member(archive, matches[0], 192 * 1024**2)
    require(hmac.compare_digest(digest, NODE_BINARY_SHA256))
    return digest

def npm_manifest(archive):
    names = set()
    files = {}
    size = 0
    for member in archive:
        name = member.name.rstrip("/")
        if name == "package" and member.isdir() and name not in names:
            names.add(name)
            continue
        parts = PurePosixPath(name).parts
        require(name.isascii() and "\\" not in name and ":" not in name
                and len(name) < 512 and name.startswith("package/")
                and all(p not in ("", ".", "..") for p in name.split("/"))
                and parts[0] == "package" and name not in names and len(names) < 4096)
        names.add(name)
        if member.isdir():
            continue
        size += member.size
        require(size <= 24 * 1024**2 and member.isfile())
        files[name] = hash_member(archive, member, 4 * 1024**2) if member.size else hashlib.sha256(b"").hexdigest()
    require(NPM_MEMBER in files and "package/package.json" in files)
    payload = json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return {"npm_cli_sha256": files[NPM_MEMBER], "npm_tree_sha256": hashlib.sha256(payload).hexdigest(),
            "npm_regular_files": len(files)}

def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: verify_producer_archives.py NODE_TAR_XZ NPM_TGZ")
    try:
        node, npm = map(Path, sys.argv[1:])
        binary = checked_tar(node, "r:xz", "sha256", NODE_TAR_SHA256, 80 * 1024**2, node_manifest)
        modules = checked_tar(npm, "r:gz", "sha512", NPM_TAR_SHA512, 16 * 1024**2, npm_manifest)
    except (OSError, tarfile.TarError, ValueError):
        raise SystemExit("Producer archives did not qualify; no bytes executed") from None
    print(json.dumps({"schema": "nico.typegen-producer-archive-check.v1", "node_binary_sha256": binary,
                      **modules}, sort_keys=True, separators=(",", ":")))

if __name__ == "__main__":
    main()
