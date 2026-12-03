#!/usr/bin/env python3
"""Materialize the exact ordinary-proof npm lock; never runs project code."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

SOURCE = "faaa10b037eb58e4175561b96dadf0d929764df4"
TREE = "2b34a0dcd034e872c21142b4c742b63e80c08714"
LOCK = "7a4616bbd023f531925ec77f63614c80dc7e94c3"
PACKAGE = "8768a9cbd64b2a1c854413f4dc2376020958a2cd"
NODE_SHA = "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
REGISTRY = "https://registry.npmjs.org/"

def need(ok):
    if not ok:
        raise ValueError("owned_dependency_precondition")

def read(path, limit):
    need(path.is_absolute() and path.resolve(strict=True) == path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit)
        raw = f.read(limit + 1)
        need(len(raw) == info.st_size)
    return raw

def oid(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()

def platform_allows(values, name):
    if values is None:
        return True
    need(type(values) is list and bool(values) and all(type(x) is str for x in values))
    choices = {value for value in values if not value.startswith("!")}
    return "!" + name not in values and (not choices or name in choices)


def compatible_packages(packages):
    eligible = {}
    excluded = set()
    for name, doc in packages.items():
        if not name:
            continue
        if all(platform_allows(doc.get(field), value) for field, value in
               (("os", "linux"), ("cpu", "x64"), ("libc", "glibc"))):
            eligible[name] = doc
        else:
            need(doc.get("optional") is True)
            excluded.add(name)
    need(len(excluded) == 28 and len(eligible) == 35)
    return eligible, excluded


def verify_npm_tree(npm, approved_tree):
    root = npm.parent.parent
    need(npm == root / "bin" / "npm-cli.js" and root.resolve(strict=True) == root
         and os.statvfs(root).f_flag & os.ST_RDONLY
         and re.fullmatch("[a-f0-9]{64}", approved_tree) is not None)
    files = {}
    total = 0
    for base, dirs, leaves in os.walk(root, followlinks=False):
        directory = Path(base)
        for name in dirs:
            path = directory / name
            need(not path.is_symlink() and path.stat().st_uid == 0
                 and os.statvfs(path).f_flag & os.ST_RDONLY)
        for leaf in leaves:
            path = directory / leaf
            name = "package/" + path.relative_to(root).as_posix()
            need(name.isascii() and len(name) < 512 and name not in files and len(files) < 4096
                 and path.resolve(strict=True) == path and os.statvfs(path).f_flag & os.ST_RDONLY)
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
                before = os.fstat(file.fileno())
                need(stat.S_ISREG(before.st_mode) and before.st_uid == 0
                     and 0 <= before.st_size <= 4 * 1024**2
                     and total + before.st_size <= 24 * 1024**2)
                data = file.read(before.st_size + 1)
                after = os.fstat(file.fileno())
                need(len(data) == before.st_size and
                     (before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                     (after.st_size, after.st_mtime_ns, after.st_ctime_ns))
            total += len(data)
            files[name] = hashlib.sha256(data).hexdigest()
    need("package/bin/npm-cli.js" in files and "package/package.json" in files)
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    need(hmac.compare_digest(hashlib.sha256(canonical).hexdigest(), approved_tree))


# Fixed status namespace consumed by the protected launcher.
_FAILURE_PHASE = 50


def materialize(stage, node, npm, cache, approved_npm, approved_npm_tree):
    global _FAILURE_PHASE
    _FAILURE_PHASE = 50
    need(os.getuid() != 0 and re.fullmatch("[a-f0-9]{64}", approved_npm) is not None)
    need(os.statvfs(node).f_flag & os.ST_RDONLY and os.statvfs(npm).f_flag & os.ST_RDONLY)
    need(hashlib.sha256(read(node, 192 * 1024**2)).hexdigest() == NODE_SHA
         and hashlib.sha256(read(npm, 1024**2)).hexdigest() == approved_npm)
    # The tree pin comes only from the independently verified npm archive.
    # It is never learned from the directory about to execute.
    _FAILURE_PHASE = 51
    verify_npm_tree(npm, approved_npm_tree)
    _FAILURE_PHASE = 52
    source = json.loads(read(stage / "source-inventory.json", 512 * 1024))
    need((source["commit"], source["tree"]) == (SOURCE, TREE))
    web = stage / "web"
    package = web / "package.json"
    lock = web / "package-lock.json"
    package_raw, lock_raw = read(package, 65536), read(lock, 65536)
    need(oid(package_raw) == PACKAGE and oid(lock_raw) == LOCK)
    locked = json.loads(lock_raw)
    packages = locked["packages"]
    need(locked["lockfileVersion"] == 3 and len(packages) == 64)
    for name, doc in packages.items():
        if name:
            need(name.startswith("node_modules/") and not doc.get("link")
                 and re.fullmatch(r"https://registry\.npmjs\.org/[A-Za-z0-9@._+%/-]+\.tgz",
                                  doc.get("resolved", "")) is not None
                 and re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", doc.get("integrity", "")) is not None)
    for target in (web / "node_modules", web / ".npmrc"):
        need(not target.exists() and not target.is_symlink())
    home = stage / "npm-home"
    home.mkdir(mode=0o700)
    # npm tracks loaded config sources by filename and rejects duplicates.
    # Keep both layers empty without pointing them at the same /dev/null.
    user_config = home / "user.npmrc"
    global_config = home / "global.npmrc"
    for config in (user_config, global_config):
        fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    env = {"LANG": "C.UTF-8", "CI": "true", "HOME": str(home), "PATH": os.defpath,
           "NPM_CONFIG_USERCONFIG": str(user_config), "NPM_CONFIG_GLOBALCONFIG": str(global_config)}
    eligible, excluded = compatible_packages(packages)
    need(cache.is_absolute() and cache.resolve(strict=True) == cache
         and (cache / "_cacache" / "content-v2" / "sha512").is_dir())
    # The previous protected step must seed and verify all archives. npm is
    # deliberately offline and cannot fall back to the registry.
    _FAILURE_PHASE = 53
    runtime = subprocess.run(
        [str(node), "-p",
         "JSON.stringify([process.platform,process.arch,Boolean(process.report.getReport().header.glibcVersionRuntime)])"],
        cwd=home, check=True, capture_output=True, timeout=10, env=env,
    )
    need(not runtime.stderr and json.loads(runtime.stdout) == ["linux", "x64", True])
    head = [str(node), str(npm)]
    version = subprocess.run(head + ["--version"], cwd=home, check=True, capture_output=True,
                             timeout=10, env=env)
    need(version.stdout.strip() == b"10.8.2" and not version.stderr)
    _FAILURE_PHASE = 54
    subprocess.run(head + ["ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
                           f"--registry={REGISTRY}", "--fetch-retries=0",
                           f"--cache={cache}"], cwd=web, env=env, check=True, timeout=180,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _FAILURE_PHASE = 55
    need(read(package, 65536) == package_raw and read(lock, 65536) == lock_raw)
    for name in excluded:
        path = web / name
        need(not path.exists() and not path.is_symlink())
    for name, locked_metadata in eligible.items():
        path = web / name
        if not path.exists() and not path.is_symlink():
            # npm may omit compatible optional content. It still cannot be
            # supplied to the compiler without a separately verified read pin.
            need(locked_metadata.get("optional") is True)
            continue
        installed = json.loads(read(path / "package.json", 1024**2))
        need(installed.get("version") == locked_metadata.get("version"))
    modules = web / "node_modules"
    for name, version in (("next", "16.3.5"), ("typescript", "6.0.3")):
        data = json.loads(read(modules / name / "package.json", 1024**2))
        need(data.get("name") == name and data.get("version") == version)

if __name__ == "__main__":
    if len(sys.argv) != 7:
        raise SystemExit("usage: materialize_deps.py STAGE NODE NPM_CLI VERIFIED_CACHE APPROVED_NPM_CLI_SHA256 APPROVED_NPM_TREE_SHA256")
    try:
        materialize(*(Path(p) for p in sys.argv[1:5]), *sys.argv[5:])
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError):
        raise SystemExit(_FAILURE_PHASE) from None
