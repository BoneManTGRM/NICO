#!/usr/bin/env python3
"""Run one fixed Next type generator in an already protected, networkless job.

The caller must stage the exact NICO source and independently verify/install
the lockfile dependencies in a read-only mount. This emits a *draft* byte
inventory only, never an assessment receipt or a trust policy.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys

SOURCE = "faaa10b037eb58e4175561b96dadf0d929764df4"
TREE = "2b34a0dcd034e872c21142b4c742b63e80c08714"
NODE_SHA = "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
ALLOWED = frozenset(("cache-life.d.ts", "root-params.d.ts", "routes.d.ts", "validator.ts"))
MAX = 1024 * 1024

def require(ok):
    if not ok:
        raise ValueError("owned_typegen_precondition")

def read(path, limit):
    require(path.resolve(strict=True) == path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit)
        data = file.read(limit + 1)
        require(len(data) == info.st_size)
    return data

def digest(path, limit):
    return hashlib.sha256(read(path, limit)).hexdigest()

def listed_source(web):
    names = set()
    for root, dirs, files in os.walk(web, followlinks=False):
        base = Path(root)
        if base == web:
            dirs[:] = [d for d in dirs if d not in ('node_modules', '.next')]
        require(all(not (base / d).is_symlink() for d in dirs))
        names.update((base / p).relative_to(web).as_posix() for p in files)
    return names

# Fixed status namespace consumed by the protected launcher.
_FAILURE_PHASE = 60


def run(stage, node, approved_inventory):
    global _FAILURE_PHASE
    _FAILURE_PHASE = 60
    require(stage.resolve(strict=True) == stage and node.resolve(strict=True) == node
            and stage.is_absolute() and node.is_absolute()
            and os.getuid() != 0
            and {p.name for p in Path("/sys/class/net").iterdir()} == {"lo"})
    web = stage / "web"
    modules = web / "node_modules"
    require(modules.resolve(strict=True) == modules
            and os.statvfs(modules).f_flag & os.ST_RDONLY
            and os.statvfs(node).f_flag & os.ST_RDONLY
            and digest(node, 192 * 1024**2) == NODE_SHA)
    _FAILURE_PHASE = 61
    manifest = read(stage / "source-inventory.json", 512 * 1024)
    require(re.fullmatch("[0-9a-f]{64}", approved_inventory) is not None
            and hashlib.sha256(manifest).hexdigest() == approved_inventory)
    source = json.loads(manifest)
    require(source.get("schema") == "nico.typegen-staged-web.v1"
            and (source.get("commit"), source.get("tree")) == (SOURCE, TREE))
    files = source.get("web_files")
    require(isinstance(files, dict) and len(files) == 200 and set(files) == listed_source(web))
    for name, value in files.items():
        relative = Path(name)
        require(not relative.is_absolute() and all(p not in ("", ".", "..") for p in relative.parts)
                and digest(web / relative, 4 * 1024**2) == value)
    _FAILURE_PHASE = 62
    next_pkg = modules / "next"
    ts_pkg = modules / "typescript"
    require(json.loads(read(next_pkg / "package.json", MAX)).get("version") == "16.3.5"
            and json.loads(read(ts_pkg / "package.json", MAX)).get("version") == "6.0.3")
    entry = next_pkg / "dist" / "bin" / "next"
    read(entry, 4 * MAX)
    output = web / ".next"
    receipt = stage / "typegen-draft-inventory.json"
    require(not output.exists() and not output.is_symlink()
            and not receipt.exists() and not receipt.is_symlink())
    home = stage / "typegen-home"
    home.mkdir(mode=0o700)
    # The pinned generator normalizes a project config before writing declarations.
    # This temporary stage is only for generation, never the exact compiler input.
    config = web / "tsconfig.json"
    original_config = read(config, MAX)
    require(hashlib.sha256(original_config).hexdigest() == files["tsconfig.json"])
    expected_generator_config = json.loads(original_config)
    options = expected_generator_config["compilerOptions"]
    includes = expected_generator_config["include"]
    require(options.get("jsx") == "preserve" and type(includes) is list
            and ".next/types/**/*.ts" in includes and ".next/dev/types/**/*.ts" not in includes)
    options["jsx"] = "react-jsx"
    includes.append(".next/dev/types/**/*.ts")
    _FAILURE_PHASE = 63
    subprocess.run([str(node), str(entry), "typegen"], cwd=web, check=True, timeout=120,
                   env={"LANG": "C.UTF-8", "CI": "true", "HOME": str(home),
                        "NEXT_TELEMETRY_DISABLED": "1", "PATH": os.defpath},
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Allow exactly the two Next 16.3.5 config adjustments, then restore the
    # original bytes. Unknown changes and every other changed source fail closed.
    _FAILURE_PHASE = 64
    require(json.loads(read(config, MAX)) == expected_generator_config)
    original_path = stage / "source-tsconfig-restore.json"
    with original_path.open("xb") as out:
        out.write(original_config)
    original_path.replace(config)
    _FAILURE_PHASE = 65
    for name, value in files.items():
        require(digest(web / name, 4 * 1024**2) == value)
    require(listed_source(web) == set(files))
    _FAILURE_PHASE = 66
    types = output / "types"
    require(types.resolve(strict=True) == types and {p.name for p in types.iterdir()} == ALLOWED)
    generated = {name: read(types / name, MAX) for name in sorted(ALLOWED)}
    require(sum(map(len, generated.values())) <= 2 * MAX)
    with receipt.open("x", encoding="ascii") as out:
        json.dump({"schema": "nico.typegen-draft-only.v1", "commit": SOURCE, "tree": TREE,
                   "source_stage_sha256": digest(stage / "source-inventory.json", 512 * 1024),
                   "node_sha256": NODE_SHA, "next_version": "16.3.5",
                   "generated": {name: hashlib.sha256(raw).hexdigest()
                                 for name, raw in generated.items()}}, out,
                  sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        out.write("\n")

if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: generate_owned_typegen.py STAGE TRUSTED_NODE APPROVED_INVENTORY_SHA256")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        raise SystemExit(_FAILURE_PHASE) from None
