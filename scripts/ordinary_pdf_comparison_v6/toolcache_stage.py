"""GitHub-hosted Actions toolcache-only route. No cache install or fallback."""
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import re
import stat

from runtime_receipt import verify_staged_tree

CACHE = Path("/opt/hostedtoolcache/Python/3.11.18/x64")
MARKER = CACHE.with_name("x64.complete")
REQUIRED = ("bin/python3.11", "lib/python3.11/os.py", "lib/python3.11/encodings/__init__.py")
HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)


def _rel(name):
    rel = PurePosixPath(name)
    if (not name or not rel.parts or rel.is_absolute() or rel.as_posix() != name
            or any(x in name for x in ("\\", "\r", "\n", "\0"))
            or any(p in (".", "..", "site-packages", "__pycache__") for p in rel.parts)
            or name.endswith((".pth", ".pyc", ".pyo"))):
        raise ValueError("cache-manifest-path")
    if (name != "bin/python3.11" and not name.startswith("lib/python3.11/")
            and not re.fullmatch(r"lib/libpython3(?:\.11)?\.so(?:\.1\.0)?", name)):
        raise ValueError("cache-manifest-scope")
    return rel


def stage_toolcache(dest, expected):
    """Require previously attested bytes, not a manifest generated from this cache."""
    if (CACHE.resolve(strict=True) != CACHE or not CACHE.is_dir()
            or not stat.S_ISREG(MARKER.lstat().st_mode)
            or type(expected) is not dict or not 0 < len(expected) <= 12000
            or not set(REQUIRED) <= expected.keys()):
        raise ValueError("cache-not-attested")
    dest = Path(dest)
    if (dest.resolve(strict=True) != dest or not dest.is_dir() or any(dest.iterdir())
            or dest.stat().st_uid != os.getuid() or stat.S_IMODE(dest.stat().st_mode) != 0o700):
        raise ValueError("cache-staging-target")
    planned = []
    for name, (size, digest) in sorted(expected.items()):
        rel = _rel(name)
        if type(size) is not int or not 0 <= size <= 128 * 1024 * 1024 or not HEX.fullmatch(digest):
            raise ValueError("cache-source-receipt")
        original = CACHE.joinpath(*rel.parts)
        canonical = original.resolve(strict=True)
        if not canonical.is_relative_to(CACHE) or canonical.parent != original.parent:
            raise ValueError("cache-source-outside-root")
        if canonical != original and not re.fullmatch(r"lib/libpython3(?:\.11)?\.so(?:\.1\.0)?",
                                                       canonical.relative_to(CACHE).as_posix()):
            raise ValueError("cache-source-unexpected-alias")
        planned.append((rel, canonical, size, digest))
    if sum(row[2] for row in planned) > 512 * 1024 * 1024:
        raise ValueError("cache-source-budget")

    for rel, path, size, digest in planned:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src:
            meta = os.fstat(src.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_size != size:
                raise ValueError("cache-source-shape")
            data = src.read(size + 1)
        if len(data) != size or sha256(data).hexdigest() != digest:
            raise ValueError("cache-source-origin")
        target = dest.joinpath(*rel.parts)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o555 if rel.parts[0] == "bin" else 0o444)
        with os.fdopen(fd, "wb") as copy:
            copy.write(data)
    # The launcher still owns sealing, verifying exact mount configuration
    # and rechecking the mounted readback before it starts either fixture.
    dest.chmod(0o755)
    verify_staged_tree(dest, expected)
