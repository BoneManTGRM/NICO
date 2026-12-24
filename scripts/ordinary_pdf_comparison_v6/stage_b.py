"""Bind all private Stage B components without exposing or persisting reports."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from hashlib import sha256

from controller import ROLES, _common_pages, run_comparison
from guarded_launcher import prepare_launcher
from image_inventory import snapshot_existing_image
from pinned_inputs import collect_inputs, stage_sqlite
from python_materialize import selected_tree
from route_admission import checked_source
from runtime_receipt import PYTHON_ARCHIVE, verify_staged_tree
from source_export import PINS, export_regular_sources, pinned_manifest
from toolcache_stage import stage_toolcache
from wheel_materialize import stage_locked_wheels

DRIVER = ("reduce_reports.py", "render_child.py", "runtime_receipt.py")
HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)


def _stage_bytes(path, data, receipt):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o444)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    receipt[path.name] = (len(data), sha256(data).hexdigest())


def _seal(root):
    # The fresh stage is host-controlled; bind targets are separately
    # verified read-only inside Docker before any candidate execution.
    for parent, dirs, files in os.walk(root, topdown=False, followlinks=False):
        p = Path(parent)
        if not stat.S_ISDIR(p.lstat().st_mode):
            raise ValueError("stage-seal-directory")
        for name in files:
            item = p / name
            mode = item.lstat().st_mode
            if not stat.S_ISREG(mode):
                raise ValueError("stage-seal-file")
            item.chmod(0o555 if mode & stat.S_IXUSR else 0o444)
        p.chmod(0o555)


def _restore_for_delete(root):
    for parent, dirs, _ in os.walk(root, topdown=True, followlinks=False):
        directory = Path(parent)
        if directory.is_dir() and not directory.is_symlink():
            directory.chmod(0o700)


def _nested_mounts(targets):
    with Path("/proc/self/mountinfo").open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if number > 10000 or len(line) > 16384:
                raise ValueError("stage-mountinfo-budget")
            bits = line.split()
            if len(bits) < 10:
                raise ValueError("stage-mountinfo-shape")
            mount = Path(re.sub(r"\\([0-7]{3})",
                                lambda match: chr(int(match[1], 8)), bits[4]))
            if any(mount.is_relative_to(path) for path in targets):
                return True
    return False


def _packages_elf(root, prefix, manifest):
    native = {}
    for name, (_, digest) in sorted(manifest.items()):
        with (root / name).open("rb") as stream:
            if stream.read(4) == b"\x7fELF":
                native[prefix + "/" + name] = digest
    if not native:
        raise ValueError("stage-empty-package-native-reference")
    return native


def launch_stage_b(*, lease, approved_sha, driver_hashes,
                   environment, checked_ref, source_checkouts, driver_source):
    """Run only after the exact hosted commit and input effects are approved.

    The host assembles independent native evidence before any fixture is started,
    from the pinned image snapshot, official archive and locked dependency bytes.
    """
    stage = "approval-and-inputs"
    try:
        lease.require_current("production", "baseline")
        checked_source(checked_ref, environment, approved_sha)
        if set(driver_hashes) != set(DRIVER) or not all(HEX.fullmatch(value) for value in driver_hashes.values()):
            raise ValueError("stage-driver-pins")
        if set(source_checkouts) != {*PINS, "current"}:
            raise ValueError("stage-checkout-roles")
        driver_source = Path(driver_source).resolve(strict=True)
        drivers = {}
        for name in DRIVER:
            with (driver_source / name).open("rb") as handle:
                blob = handle.read(512 * 1024 + 1)
            if not 0 < len(blob) <= 512 * 1024 or sha256(blob).hexdigest() != driver_hashes[name]:
                raise ValueError("stage-driver-identity")
            drivers[name] = blob
        with tempfile.TemporaryDirectory(prefix="nico-pdf-stage-b-") as directory:
            root = Path(directory)
            try:
                stage = "verified-materialization"
                py, deps = root / "python", root / "deps"
                py.mkdir(mode=0o700)
                deps.mkdir(mode=0o700)
                reference, python_input, wheels = (root / leaf for leaf in
                    ("source-python", "input-python", "input-wheels"))
                for directory_ in (reference, python_input, wheels):
                    directory_.mkdir(mode=0o700)
                stage = "pinned-image-reference"
                # Never use mutable network inputs during fixture execution.
                image = snapshot_existing_image(root, lease)
                stage = "pinned-public-inputs"
                history_dir = root / "input-historical"
                history_dir.mkdir(mode=0o700)
                collect_inputs(lease, python_input, wheels, history_dir)
                stage = "python-reference-layout"
                interpreter_receipt = selected_tree(python_input / PYTHON_ARCHIVE, ".", reference)
                stage = "exact-python-cache-match"
                stage_toolcache(py, interpreter_receipt)
                stage = "pinned-sqlite-library"
                sqlite = stage_sqlite(lease, root, py)
                staged_python = {**interpreter_receipt, "lib/libsqlite3.so.0": sqlite}
                stage = "locked-wheel-and-font-files"
                history = root / "historical-deps"
                history.mkdir(mode=0o700)
                deps_by_control = {True: history, False: deps}
                receipts_by_control = {
                    True: stage_locked_wheels(history_dir, history, historical=True),
                    False: stage_locked_wheels(wheels, deps),
                }
                stage = "native-reference-pinning"
                catalogs = {}
                manifests = {}
                for control, dep_receipt in receipts_by_control.items():
                    deps = deps_by_control[control]
                    native_files = {key: val["sha256"] for key, val in image["elf_files"].items()}
                    for native in ({"/runtime/python/lib/libsqlite3.so.0": sqlite[1]},
                                   _packages_elf(reference, "/runtime/python", interpreter_receipt),
                                   _packages_elf(deps, "/runtime/deps", dep_receipt)):
                        if native_files.keys() & native.keys():
                            raise ValueError("stage-ambiguous-native-origin")
                        native_files.update(native)
                    native = json.dumps({"baseline": native_files, "structural": native_files},
                                        sort_keys=True, separators=(",", ":")).encode("ascii")
                    if not 0 < len(native) <= 768 * 1024:
                        raise ValueError("stage-native-reference-budget")
                    catalogs[control] = native_files
                    manifests[control] = native
                stage = "credential-free-source-export"
                mounts = {}
                receipts = {}
                for role in ROLES:
                    fixture, driver = root / (role + "-source"), root / (role + "-driver")
                    fixture.mkdir(mode=0o700)
                    driver.mkdir(mode=0o700)
                    spec = pinned_manifest(source_checkouts[role], role, lease)
                    export_regular_sources(source_checkouts[role], fixture, spec)
                    driver_receipt = {}
                    for name, blob in drivers.items():
                        _stage_bytes(driver / name, blob, driver_receipt)
                    control = role in PINS
                    deps = deps_by_control[control]
                    _stage_bytes(driver / "runtime-native.json", manifests[control], driver_receipt)
                    mounts[role] = {"/runtime/python": py, "/runtime/deps": deps,
                                    "/fixture": fixture, "/driver": driver}
                    receipts[role] = driver_receipt
                _seal(root)
                stage = "guarded-comparison"
                def verify(role, mode, actual):
                    if actual != {k: str(v) for k, v in mounts[role].items()}:
                        raise ValueError("stage-mount-path")
                    if _nested_mounts(tuple(mounts[role].values())):
                        raise ValueError("stage-unexpected-submount")
                    verify_staged_tree(py, staged_python)
                    verify_staged_tree(mounts[role]["/runtime/deps"], receipts_by_control[role in PINS])
                    verify_staged_tree(mounts[role]["/driver"], receipts[role])
                    # Source files were materialized from verified immutable
                    # git objects into a fresh sealed host-only directory.
                run = prepare_launcher(lease, mounts.__getitem__, verify)
                def read_pages(pdf):
                    lease.require_current("current", "structural")
                    verify_staged_tree(py, staged_python)
                    pages = _common_pages(pdf, py, wheels / "pypdf-7.2.0-py3-none-any.whl")
                    lease.require_current("current", "structural")
                    return pages

                return run_comparison(run, catalogs, read_pages)
            finally:
                _restore_for_delete(root)
    except Exception:
        # The public status never prints raw child output, paths, or exceptions.
        return {"status": "held", "stage": stage}
