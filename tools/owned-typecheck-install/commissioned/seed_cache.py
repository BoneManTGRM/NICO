#!/usr/bin/env python3
"""Seed only pinned npm 10.8.2 cacache content for the exact owned NICO lock."""
import base64
import hashlib
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile

ARCHIVE_SHA = "896904d37a896595eff8e40d4e5dc4af78fb339ed21c4baea5cefa644a68a8b4"
INVENTORY_SHA = "224370856f4fdbb7ffc736234c15a1af72356d0b0d02642fcac961ab97b48abc"
LOCK = "7a4616bbd023f531925ec77f63614c80dc7e94c3"
CAP = 110 * 1024**2
BATCH = 64 * 1024

def need(condition):
    if not condition:
        raise ValueError("unverified_owned_cache")

def seed(lock, archive, out):
    raw = lock.read_bytes()
    need(hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == LOCK)
    packages = json.loads(raw)["packages"]
    need(out.is_absolute() and not out.exists() and not out.is_symlink())
    need(0 < archive.stat().st_size <= CAP)
    def allowed(values, name):
        return values is None or ("!" + name not in values
            and (name in values or all(v.startswith("!") for v in values)))
    eligible = {n for n, item in packages.items() if n and all(
        allowed(item.get(key), value)
        for key, value in (("cpu", "x64"), ("os", "linux"), ("libc", "glibc")))}
    need(len(eligible) == 35)
    with archive.open("rb") as fd:
        digest = hashlib.file_digest(fd, "sha256").hexdigest()
        need(digest == ARCHIVE_SHA)
        fd.seek(0)
        with tarfile.open(fileobj=fd, mode="r:") as src:
            payload = {}
            for item in src:
                name = item.name.removeprefix("./")
                if item.isdir() and name == ".":
                    continue
                need(item.isfile() and 0 < item.size <= CAP and len(payload) < 36
                     and name not in payload
                     and (name == "manifest.json" or re.fullmatch("[a-f0-9]{128}\\.tgz", name)))
                payload[name] = item
            need(len(payload) == 36 and "manifest.json" in payload)
            manifest = src.extractfile(payload.pop("manifest.json")).read(32 * 1024)
            need(hashlib.sha256(manifest).hexdigest() == INVENTORY_SHA)
            entries = json.loads(manifest)["entries"]
            need(set(entries) == eligible)
            members = {}
            for key, spec in entries.items():
                need((packages[key]["resolved"], packages[key]["integrity"]) ==
                     (spec["url"], spec["integrity"]))
                digest = base64.b64decode(spec["integrity"][7:], validate=True).hex()
                need(spec["name"] == digest + ".tgz" and spec["name"] not in members
                     and spec["name"] in payload)
                members[spec["name"]] = (digest, spec)
            need(set(members) == set(payload))
            with tempfile.TemporaryDirectory(dir=out.parent, prefix=".owned-npm-cache-") as tmp:
                cache = Path(tmp) / "ready"
                cache.mkdir(mode=0o700)
                for name, (hex_digest, spec) in sorted(members.items()):
                    parent = cache / "_cacache" / "content-v2" / "sha512" / hex_digest[:2] / hex_digest[2:4]
                    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    target = parent / hex_digest[4:]
                    h, h256, size = hashlib.sha512(), hashlib.sha256(), 0
                    with src.extractfile(payload[name]) as inp, target.open("xb") as fd_out:
                        for block in iter(lambda: inp.read(BATCH), b""):
                            size += len(block)
                            need(size <= spec["bytes"])
                            h.update(block)
                            h256.update(block)
                            fd_out.write(block)
                    need(size == spec["bytes"] and h.hexdigest() == hex_digest
                         and h256.hexdigest() == spec["sha256"])
                # Same-filesystem publication only after all independent pins match.
                # A commissioned runner supplies a private single-owner parent.
                need(not out.exists() and not out.is_symlink())
                cache.rename(out)
    print(json.dumps({"archive_sha256": ARCHIVE_SHA, "inventory_sha256": INVENTORY_SHA,
                      "cached_archives": len(members), "total_bytes": sum(x["bytes"] for x in entries.values())},
                     sort_keys=True, separators=(",", ":")))

if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: seed_cache.py EXACT_LOCK ARCHIVE NEW_ABSOLUTE_CACHE")
    try:
        seed(*(Path(p) for p in sys.argv[1:]))
    except (ValueError, KeyError, OSError, tarfile.TarError):
        raise SystemExit("Owned npm archive cache did not qualify") from None
