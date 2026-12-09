"""Read-only exact-lock npm content preflight; no install or compiler execution."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import stat

LOCK = "a74cf1dc5d13b017a7f4b9df46cc5aa2420422ee790350ed93c5930fbe634c01"
PLATFORM = (("os", "linux"), ("cpu", "x64"), ("libc", "glibc"))
LIMIT = 256 << 20


def object_set(raw):
    if hashlib.sha256(raw).hexdigest() != LOCK:
        raise ValueError("lock is outside the reviewed scope")
    by_hash = {}
    for name, entry in json.loads(raw)["packages"].items():
        if not name or not all(not (selectors := entry.get(field))
                                or (f"!{value}" not in selectors
                                    and (value in selectors or all(v.startswith("!") for v in selectors)))
                                for field, value in PLATFORM):
            continue
        s = entry["integrity"]
        if not s.startswith("sha512-") or not entry["resolved"].startswith("https://registry.npmjs.org/"):
            raise ValueError("unsupported locked registry object")
        raw_hash = base64.b64decode(s[7:], validate=True)
        if len(raw_hash) != 64:
            raise ValueError("wrong integrity length")
        by_hash.setdefault(raw_hash.hex(), []).append(name)
    if len(by_hash) != 36:
        raise ValueError("unexpected object count")
    return by_hash


def verify(cache, objects):
    cache = Path(cache).resolve(strict=True)
    total = 0
    for h in sorted(objects):
        file = cache.joinpath("_cacache","content-v2","sha512",h[:2],h[2:4],h[4:])
        if file.resolve(strict=True) != file:
            raise ValueError("cache path is redirected")
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= min(128 << 20, LIMIT-total):
                raise ValueError("cache object size outside scope")
            sha = hashlib.sha512()
            count = 0
            while block := handle.read(1 << 20):
                count += len(block)
                if count > info.st_size:
                    raise ValueError("cache object changed")
                sha.update(block)
            if count != info.st_size or sha.hexdigest() != h:
                raise ValueError("cache integrity mismatch")
            total += count
    return total


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lock", type=Path)
    p.add_argument("--npm-cache", type=Path)
    args = p.parse_args()
    with args.lock.open("rb") as f:
        raw = f.read((2 << 20) + 1)
    try:
        if not 0 < len(raw) <= 2 << 20:
            raise ValueError("invalid lock size")
        objects = object_set(raw)
        total = verify(args.npm_cache, objects) if args.npm_cache else None
        print(json.dumps({"lock_sha256": LOCK, "required_object_count": len(objects),
                          "objects_sha256": hashlib.sha256("\n".join(sorted(objects)).encode()).hexdigest(),
                          "objects_verified": args.npm_cache is not None, "verified_bytes": total,
                          "offline_install_verified": False, "compiler_qualified": False}))
        return 0
    except (ValueError, OSError, KeyError):
        print("Front-end dependency cache preflight did not pass.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
