"""Source-only draft for a hash-pinned CPython distribution; never installs it."""
from hashlib import sha256
import io
import os
from pathlib import Path, PurePosixPath
import stat
import tarfile

from runtime_receipt import PYTHON_ARCHIVE, PYTHON_ARCHIVE_SHA

BASE_FILES = {"bin/python3.11", "lib/python3.11/os.py", "lib/python3.11/encodings/__init__.py"}
# The fixture launches the versioned executable by absolute path.
# Unversioned aliases are intentionally outside both archive and cache readback.
ALIAS_NAMES = {"lib/libpython3.11.so", "lib/libpython3.so"}
MAX_ARCHIVE = 128 * 1024 * 1024
MAX_OUTPUT = 512 * 1024 * 1024


def _normalized(raw):
    path = PurePosixPath(raw)
    if (not raw or len(raw) > 1024 or path.is_absolute()
            or any(x in raw for x in ("\\", "\0", "\r", "\n"))
            or any(part in ("", ".", "..") for part in raw.split("/"))
            or path.as_posix() != raw):
        raise ValueError("python-archive-path")
    return path


def selected_tree(archive, approved_prefix, output):
    """Materialize only approved interpreter inputs without running setup.sh.

    Prefix must be set from the independently reviewed official archive
    inventory. The same already-hashed byte buffer feeds listing and copying.
    """
    archive, output = Path(archive), Path(output)
    if (archive.name != PYTHON_ARCHIVE or output.resolve(strict=True) != output
            or not output.is_dir() or any(output.iterdir())
            or stat.S_IMODE(output.stat().st_mode) != 0o700
            or output.stat().st_uid != os.getuid()):
        raise ValueError("python-archive-stage-target")
    prefix = PurePosixPath(".") if approved_prefix == "." else _normalized(approved_prefix)
    fd = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        meta = os.fstat(source.fileno())
        if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= MAX_ARCHIVE:
            raise ValueError("python-archive-input")
        compressed = source.read(MAX_ARCHIVE + 1)
    if len(compressed) != meta.st_size or sha256(compressed).hexdigest() != PYTHON_ARCHIVE_SHA:
        raise ValueError("python-archive-digest")

    declared = set()
    regular = {}
    aliases = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(compressed), mode="r:gz") as tar:
        for index, item in enumerate(tar, 1):
            if index > 60000 or item.size < 0 or item.size > MAX_ARCHIVE:
                raise ValueError("python-archive-member-budget")
            total += item.size
            if total > MAX_OUTPUT:
                raise ValueError("python-archive-output-budget")
            raw = item.name.removeprefix("./").removesuffix("/")
            if not raw and item.isdir():
                continue
            name = _normalized(raw)
            if name in declared:
                raise ValueError("python-archive-duplicate-member")
            declared.add(name)
            if not name.is_relative_to(prefix) or name == prefix:
                continue
            relative = name.relative_to(prefix).as_posix()
            parts = relative.split("/")
            include = (
                relative in BASE_FILES or relative in ALIAS_NAMES
                or relative in {"lib/libpython3.11.so", "lib/libpython3.11.so.1.0", "lib/libpython3.so"}
                or (relative.startswith("lib/python3.11/")
                    and not ({"site-packages", "ensurepip", "__pycache__"} & set(parts))
                    and not relative.endswith((".pth", ".pyc", ".pyo")))
            )
            if not include or item.isdir():
                continue
            if item.issym():
                if (relative not in ALIAS_NAMES or len(PurePosixPath(item.linkname).parts) != 1
                        or item.linkname != _normalized(item.linkname).name):
                    raise ValueError("python-archive-unsupported-alias")
                aliases[relative] = (PurePosixPath(relative).parent / item.linkname).as_posix()
            elif item.isreg() and not (item.mode & 0o7000 or item.sparse):
                regular[relative] = item
            else:
                raise ValueError("python-archive-unsupported-entry")
        if not BASE_FILES <= regular.keys() or any(target not in regular for target in aliases.values()):
            raise ValueError("python-archive-incomplete")

        manifest = {}
        selected = {**regular, **{alias: regular[target] for alias, target in aliases.items()}}
        for relative, item in sorted(selected.items()):
            dest = output.joinpath(*PurePosixPath(relative).parts)
            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            stream = tar.extractfile(item)
            if stream is None:
                raise ValueError("python-archive-member-missing")
            with stream:
                content = stream.read(item.size + 1)
            if len(content) != item.size:
                raise ValueError("python-archive-member-length")
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o555 if relative.startswith("bin/") else 0o444)
            with os.fdopen(fd, "wb") as sink:
                sink.write(content)
            manifest[relative] = (len(content), sha256(content).hexdigest())
    # The caller still verifies the tree and mount seals independently before
    # launch and checks the effective archive version/ELF closure in the capsule.
    return manifest
