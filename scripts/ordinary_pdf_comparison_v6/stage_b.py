"""Bind all private Stage B components without exposing or persisting reports."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from hashlib import sha256

from controller import ROLES
from guarded_launcher import GuardedHold, prepare_launcher
from image_inventory import snapshot_existing_image
from pinned_inputs import collect_inputs
from python_materialize import selected_tree
from route_admission import checked_source
from runtime_receipt import PYTHON_ARCHIVE, checked_import_ids, verify_staged_tree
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


def _import_catalog(fixture, spec, deps, dep_receipt, py, python_receipt):
    # Only pinned, staged Python files. IDs are deterministic within the
    # three immutable roots. A collision or ambiguous mapping stops launch.
    catalog = {}
    seen = set()
    for base, root, entries, kind in (
        ("/fixture/", fixture, spec, "P"),
        ("/runtime/deps/", deps, dep_receipt, "D"),
        ("/runtime/python/", py, python_receipt, "S"),
    ):
        for name in sorted(entries):
            if not name.endswith(".py"):
                continue
            tag = kind
            if kind == "P":
                if name == "nico/__init__.py":
                    tag = "I"
                elif name == "tests/test_comprehensive_report_package_v2.py":
                    tag = "F"
                elif not name.startswith("nico/"):
                    continue
            path = base + name
            prefix = tag + sha256(path.encode("utf-8")).hexdigest()[:12]
            if prefix in seen or len(seen) >= 20000:
                raise ValueError("import-catalog-ambiguous")
            seen.add(prefix)
            with (root / name).open("rb") as stream:
                lines = sum(1 for _ in stream)
            if lines > 999999:
                raise ValueError("import-site-budget")
            catalog[path] = (prefix, lines)
    return catalog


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
        if set(source_checkouts) != set(PINS):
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
                collect_inputs(lease, python_input, wheels)
                stage = "python-reference-layout"
                interpreter_receipt = selected_tree(python_input / PYTHON_ARCHIVE, ".", reference)
                stage = "exact-python-cache-match"
                stage_toolcache(py, interpreter_receipt)
                stage = "locked-wheel-and-font-files"
                dep_receipt = stage_locked_wheels(wheels, deps)
                stage = "native-reference-pinning"
                native_files = {key: val["sha256"] for key, val in image["elf_files"].items()}
                for native in (_packages_elf(reference, "/runtime/python", interpreter_receipt),
                               _packages_elf(deps, "/runtime/deps", dep_receipt)):
                    if native_files.keys() & native.keys():
                        raise ValueError("stage-ambiguous-native-origin")
                    native_files.update(native)
                native = json.dumps({"baseline": native_files, "structural": native_files},
                                    sort_keys=True, separators=(",", ":")).encode("ascii")
                if not 0 < len(native) <= 768 * 1024:
                    raise ValueError("stage-native-reference-budget")
                stage = "credential-free-source-export"
                mounts = {}
                receipts = {}
                for role in ROLES:
                    fixture, driver = root / (role + "-source"), root / (role + "-driver")
                    fixture.mkdir(mode=0o700)
                    driver.mkdir(mode=0o700)
                    spec = pinned_manifest(source_checkouts[role], role)
                    export_regular_sources(source_checkouts[role], fixture, spec)
                    driver_receipt = {}
                    for name, blob in drivers.items():
                        _stage_bytes(driver / name, blob, driver_receipt)
                    _stage_bytes(driver / "runtime-native.json", native, driver_receipt)
                    if role == "production":
                        catalog = _import_catalog(fixture, spec, deps, dep_receipt,
                                                  py, interpreter_receipt)
                        table = json.dumps(catalog, sort_keys=True, separators=(",", ":")).encode("ascii")
                        if not 0 < len(table) <= 2 * 1024 * 1024:
                            raise ValueError("import-catalog-budget")
                        _stage_bytes(driver / "import-sites.json", table, driver_receipt)
                    mounts[role] = {"/runtime/python": py, "/runtime/deps": deps,
                                    "/fixture": fixture, "/driver": driver}
                    receipts[role] = driver_receipt
                _seal(root)
                stage = "guarded-import"
                def verify(role, mode, actual):
                    if actual != {k: str(v) for k, v in mounts[role].items()}:
                        raise ValueError("stage-mount-path")
                    if _nested_mounts(tuple(mounts[role].values())):
                        raise ValueError("stage-unexpected-submount")
                    verify_staged_tree(py, interpreter_receipt)
                    verify_staged_tree(deps, dep_receipt)
                    verify_staged_tree(mounts[role]["/driver"], receipts[role])
                    # Source files were materialized from verified immutable
                    # git objects into a fresh sealed host-only directory.
                run = prepare_launcher(lease, mounts.__getitem__, verify)
                try:
                    payload = run("production", "baseline")
                except GuardedHold as hold:
                    return {"status": "held", "stage": hold.stage, "control": "production"}
                return checked_import_ids(payload, catalog)
            finally:
                _restore_for_delete(root)
    except Exception:
        # The public status never prints raw child output, paths, or exceptions.
        return {"status": "held", "stage": stage}
