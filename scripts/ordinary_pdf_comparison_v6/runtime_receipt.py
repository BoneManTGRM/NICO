"""Private input verifier shared by the Stage B launcher and render child."""
from hashlib import file_digest
import os
from pathlib import Path, PurePosixPath
import re
import stat

HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
PYTHON_ARCHIVE = "python-3.11.18-linux-24.04-x64.tar.gz"
PYTHON_ARCHIVE_SHA = "099ef30fc27f0d7067a67be5a5fb7fd66154cfa1e4186c88f71c3a3070c81abc"
CAPSULE_MAP_ROOTS = ("/runtime/python", "/runtime/deps", "/usr/lib", "/usr/lib64")


def _sha(path, size_limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0 <= st.st_size <= size_limit:
            raise ValueError("runtime-file-type-or-budget")
        digest = file_digest(stream, "sha256").hexdigest()
        current = os.fstat(stream.fileno())
        stable = ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(current, key) != getattr(st, key) for key in stable):
            raise ValueError("runtime-file-changed-during-read")
    return st.st_size, digest


def verify_cpython_archive(directory):
    # Return the exact file identity only. A future staging step must bind the
    # archive's bytes to the installed tree, not accept a matching version label.
    path = Path(directory).resolve(strict=True) / PYTHON_ARCHIVE
    size, digest = _sha(path, 128 * 1024 * 1024)
    if not size or digest != PYTHON_ARCHIVE_SHA:
        raise ValueError("runtime-archive-identity")
    return path


def verify_staged_tree(root, expected):
    """Verify exact mounted regular files against a separately derived manifest."""
    root = Path(root)
    if (root.resolve(strict=True) != root or not root.is_dir()
            or type(expected) is not dict or not 0 < len(expected) <= 65000):
        raise ValueError("staged-tree-shape")
    seen = set()
    expected_dirs = {p.as_posix() for name in expected for p in PurePosixPath(name).parents}
    total = 0
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        directory = Path(dirpath)
        meta = directory.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_mode & 0o005 != 0o005:
            raise ValueError("staged-directory-unreadable")
        for name in dirs:
            child = directory / name
            rel = child.relative_to(root).as_posix()
            if rel not in expected_dirs or not stat.S_ISDIR(child.lstat().st_mode):
                raise ValueError("staged-unexpected-directory")
        for name in files:
            child = directory / name
            rel = child.relative_to(root).as_posix()
            meta = child.lstat()
            if (rel in seen or rel not in expected or not stat.S_ISREG(meta.st_mode)
                    or not meta.st_mode & 0o004 or meta.st_mode & 0o022 or meta.st_nlink != 1):
                raise ValueError("staged-unexpected-file")
            if _sha(child, 128 * 1024 * 1024) != tuple(expected[rel]):
                raise ValueError("staged-file-identity")
            total += meta.st_size
            if total > 1024 * 1024 * 1024:
                raise ValueError("staged-byte-budget")
            seen.add(rel)
    if seen != expected.keys():
        raise ValueError("staged-missing-file")


def verify_native_maps(expected, *, complete):
    """Compare mapped ELF bytes to pinned origins, not to observed hashes."""
    if (type(expected) is not dict or not 0 < len(expected) <= 4096
            or any(type(path) is not str or not Path(path).is_absolute()
                   or type(digest) is not str or not HEX.fullmatch(digest)
                   for path, digest in expected.items())):
        raise ValueError("runtime-native-manifest")
    loaded = set()
    with Path("/proc/self/maps").open(encoding="utf-8") as maps:
        for number, line in enumerate(maps, 1):
            if number > 15000 or len(line) > 16384:
                raise ValueError("runtime-native-map-budget")
            row = line.rstrip("\n").split(None, 5)
            if len(row) < 6 or not row[5].startswith("/"):
                continue
            if row[5].endswith(" (deleted)"):
                raise ValueError("runtime-deleted-mapping")
            path = Path(row[5]).resolve(strict=True)
            if not any(path.is_relative_to(root) for root in CAPSULE_MAP_ROOTS):
                raise ValueError("runtime-unapproved-mapping-origin")
            with path.open("rb") as stream:
                if stream.read(4) != b"\x7fELF":
                    continue
            loaded.add(str(path))
    interpreter = str(Path("/proc/self/exe").resolve(strict=True))
    if (interpreter not in loaded or not loaded <= expected.keys()
            or (complete and loaded != expected.keys())):
        raise ValueError("runtime-native-set")
    for name in loaded:
        if _sha(Path(name), 128 * 1024 * 1024)[1] != expected[name]:
            raise ValueError("runtime-native-origin-bytes")
    return tuple(sorted(loaded))


# V15: only a bounded, host-allowlisted sequence of site IDs may be returned.
# No exception strings, untrusted type names, frame paths or payloads.
_CATEGORIES = ((ModuleNotFoundError, "missing"), (ImportError, "import"),
               (PermissionError, "permission"), (OSError, "os"),
               (RuntimeError, "runtime"), (ValueError, "value"),
               (TypeError, "type"), (AttributeError, "attribute"),
               (Exception, "other"))
_UNKNOWN = "U"
_FIELDS = ("outer", "project", "dependency", "stdlib", "deepest", "terminal")


def import_ids(exc, catalog):
    category = next(label for cls, label in _CATEGORIES if isinstance(exc, cls))
    ids = dict.fromkeys(_FIELDS, _UNKNOWN)
    tb = exc.__traceback__
    for _ in range(96):
        if tb is None:
            break
        # An unrecognized terminal frame must never look like an initializer-only error.
        ids["terminal"] = _UNKNOWN
        entry = catalog.get(tb.tb_frame.f_code.co_filename)
        if entry and type(tb.tb_lineno) is int and 1 <= tb.tb_lineno <= entry[1]:
            prefix = entry[0]
            site = f"{prefix}-{tb.tb_lineno:06d}"
            kind = prefix[0]
            if kind == "I" and ids["outer"] == _UNKNOWN:
                ids["outer"] = site
            if kind == "P":
                ids["project"] = site
            if kind == "D":
                ids["dependency"] = site
            if kind == "S":
                ids["stdlib"] = site
            ids["deepest"] = site
            ids["terminal"] = site
        tb = tb.tb_next
    if tb is not None:
        ids = dict.fromkeys(_FIELDS, _UNKNOWN)
    return "|".join([category, *ids.values()]).encode("ascii")


def checked_import_ids(raw, catalog):
    # Rebuild the admissible space from the launcher's own frozen manifests.
    if type(raw) is not bytes or not 0 < len(raw) <= 144:
        raise ValueError("import-budget")
    if raw == b"imported":
        return {"status": "imported", "control": "production"}
    category, *values = raw.decode("ascii").split("|")
    if category not in {label for _, label in _CATEGORIES} or len(values) != len(_FIELDS):
        raise ValueError("import-shape")
    bounds = {prefix: limit for prefix, limit in catalog.values()}
    for value, kinds in zip(values, ("I", "P", "D", "S", "IPDSF", "IPDSF")):
        if value == _UNKNOWN:
            continue
        if not re.fullmatch(r"[IPDSF][0-9a-f]{12}-[0-9]{6}", value):
            raise ValueError("import-format")
        prefix, number = value.split("-")
        if prefix[0] not in kinds or not 1 <= int(number) <= bounds.get(prefix, 0):
            raise ValueError("import-site")
    if values[-1] != _UNKNOWN and values[-1] != values[-2]:
        raise ValueError("import-terminal")
    return {"status": "held", "control": "production", "category": category,
            **dict(zip(_FIELDS, values))}
