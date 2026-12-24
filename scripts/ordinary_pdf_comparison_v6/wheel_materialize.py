"""Private strict wheel plan, before any approved staging write. Not run."""
from pathlib import PurePosixPath
import re
import stat
import zipfile

LIMIT_FILES = 60_000
LIMIT_BYTES = 512 * 1024 * 1024
LIMIT_FILE = 64 * 1024 * 1024
SAFE_SEGMENT = re.compile(r"[A-Za-z0-9_.+@, ()-]+", re.ASCII)

def layout_for_verified_wheel(wheel, dist_prefix, seen, budget, *, archive_name):
    """Return central-directory input paths and staged output paths.
    Caller holds the same authenticated archive read-only for plan and copy.
    Cannot import, write, start pip or follow symlinks.
    """
    if not isinstance(wheel, zipfile.ZipFile):
        raise ValueError("not-verified-zip-handle")
    datadir = dist_prefix + ".data"
    raw_seen = set()
    plan = []
    next_seen = set(seen)
    for node in wheel.infolist():
        name = node.filename
        raw = name.removesuffix("/")
        bits = raw.split("/")
        if (not raw or len(raw) > 1024 or len(bits) > 25 or name != node.orig_filename
                or any(not SAFE_SEGMENT.fullmatch(p) or p in (".", "..") for p in bits)
                or raw in raw_seen or node.flag_bits & 1):
            raise ValueError("wheel-path")
        raw_seen.add(raw)
        kind = stat.S_IFMT(node.external_attr >> 16)
        if node.is_dir():
            if kind not in (0, stat.S_IFDIR):
                raise ValueError("wheel-directory-type")
            continue
        if kind not in (0, stat.S_IFREG):
            raise ValueError("wheel-file-type")
        if bits[0] == datadir:
            if len(bits) < 3:
                raise ValueError("wheel-data-path")
            if bits[1] == "scripts":
                # Native command launchers are outside the approved import-only
                # environment. Actual report rendering must not start them.
                continue
            # Keep non-runtime install data out of the import-only mount.
            # Match only the two checksum-pinned members proven by the audit.
            if (archive_name, name) in {
                ("bandit-1.9.4-py3-none-any.whl", "bandit-1.9.4.data/data/share/man/man1/bandit.1"),
                ("greenlet-3.5.6-cp311-cp311-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl",
                 "greenlet-3.5.6.data/headers/greenlet.h"),
            }:
                if node.file_size != (6545 if bits[1] == "data" else 4755):
                    raise ValueError("wheel-quarantine-size")
                continue
            if bits[1] not in {"purelib", "platlib"}:
                raise ValueError("wheel-data-category")
            bits = bits[2:]
        if (archive_name == "playwright-1.61.0-py3-none-manylinux1_x86_64.whl"
                and name == "playwright/driver/node"):
            # The wheel is checksum-pinned; its standalone Node launcher is
            # not an importable dependency of this PDF-only runtime.
            if node.file_size != 123_459_976:
                raise ValueError("wheel-quarantine-size")
            continue
        if (archive_name == "setuptools-84.2.1-py3-none-any.whl"
                and name == "distutils-precedence.pth"):
            # The locked archive authenticates these inert bytes. Never stage
            # them on an import path or ask site to execute the file.
            if not 0 < node.file_size <= 4096:
                raise ValueError("wheel-quarantine-budget")
            continue
        if any(p.endswith((".pth", ".pyc", ".pyo")) or p == "__pycache__" for p in bits):
            raise ValueError("wheel-startup-or-bytecode")
        dest = PurePosixPath(*bits)
        if not 0 <= node.file_size <= LIMIT_FILE or dest in next_seen:
            raise ValueError("wheel-conflict-or-size")
        budget += node.file_size
        next_seen.add(dest)
        if len(next_seen) > LIMIT_FILES or budget > LIMIT_BYTES:
            raise ValueError("wheel-budget")
        plan.append((name, dest, node.file_size))
    return plan, next_seen, budget

def reject_file_directory_conflicts(all_paths):
    for path in all_paths:
        if any(parent in all_paths for parent in path.parents):
            raise ValueError("wheel-directory-conflict")

import io
import os
from hashlib import sha256
from pathlib import Path
from wheel_pins import HISTORICAL, FONTS, REPORTLAB, WHEELS, verify_reportlab_fonts


def _archive_bytes(root, filename, pins):
    path = root / filename
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= LIMIT_FILE:
            raise ValueError("wheel-archive-type")
        raw = f.read(st.st_size + 1)
    if len(raw) != st.st_size or sha256(raw).hexdigest() != pins[filename]:
        raise ValueError("wheel-archive-content")
    return raw


def _distribution(wheel, filename):
    # Locked wheel filename independently defines the metadata directory.
    dist, version, *_ = filename[:-4].split("-")
    expected = f"{dist}-{version}"
    anchors = {name for name in wheel.namelist()
               if name.count("/") == 1 and name.endswith(".dist-info/WHEEL")}
    if anchors != {f"{expected}.dist-info/WHEEL"}:
        raise ValueError("wheel-dist-identity")
    return expected


def stage_locked_wheels(archives, dest, *, historical=False):
    """Approved preparation only. No pip, imports, subprocesses or network."""
    pins = HISTORICAL if historical else WHEELS
    archives, dest = Path(archives), Path(dest)
    if (archives.is_symlink() or dest.is_symlink() or not archives.is_dir()
            or not dest.is_dir() or any(dest.iterdir())
            or {p.name for p in archives.iterdir()} != set(pins)):
        raise ValueError("wheel-stage-input")
    # Keep the destination inaccessible to other processes until the
    # outer sealer has verified every input and made the bind root read-only.
    if stat.S_IMODE(dest.stat().st_mode) != 0o700 or dest.stat().st_uid != os.getuid():
        raise ValueError("wheel-stage-ownership")

    paths = set()
    budget = 0
    archive_budget = 0
    font_pins = None
    manifest = {}
    for filename in sorted(pins):
        data = _archive_bytes(archives, filename, pins)
        archive_budget += len(data)
        if archive_budget > LIMIT_BYTES:
            raise ValueError("wheel-input-budget")
        if filename == REPORTLAB:
            font_pins = verify_reportlab_fonts(data)
        with zipfile.ZipFile(io.BytesIO(data)) as wheel:
            plan, paths, budget = layout_for_verified_wheel(
                wheel, _distribution(wheel, filename), paths, budget, archive_name=filename
            )
            reject_file_directory_conflicts(paths)
            for original, relative, size in plan:
                # Read through the verified handle; ZipFile validates CRC on
                # full reads. Avoid returning or logging filenames or data.
                with wheel.open(original) as member:
                    content = member.read(size + 1)
                if len(content) != size:
                    raise ValueError("wheel-stage-member-size")
                target = dest.joinpath(*relative.parts)
                target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o444)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(content)
                manifest[relative.as_posix()] = (size, sha256(content).hexdigest())
    if font_pins is None or any(
        manifest.get("reportlab/fonts/" + name, (None, None))[1] != font_pins[name]
        for name in FONTS
    ):
        raise ValueError("staged-reportlab-fonts")
    return manifest
