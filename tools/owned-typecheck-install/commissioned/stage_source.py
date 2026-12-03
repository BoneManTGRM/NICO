#!/usr/bin/env python3
"""Stage owned NICO web inputs only. Never installs, builds, or attests a result."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

SOURCE = "faaa10b037eb58e4175561b96dadf0d929764df4"
TREE = "2b34a0dcd034e872c21142b4c742b63e80c08714"
WEB = "apps/web/"
PINNED = {
    "package.json": "8768a9cbd64b2a1c854413f4dc2376020958a2cd",
    "package-lock.json": "7a4616bbd023f531925ec77f63614c80dc7e94c3",
    "tsconfig.json": "933f02a9990bc4710b86507da9eb3bf8b283ff22",
    "next-env.d.ts": "ce4e94a6b10f160ee021fe18939af160d2927dcf",
    "next.config.js": "41f4e09e497457f5beb821c5600928da76c14d12",
}
CAP_FILES, CAP_MEMBER, CAP_TOTAL = 3000, 4 * 1024**2, 20 * 1024**2
FILE = re.compile(r"[A-Za-z0-9_./@()+,\[\] -]+")


def stage(root, output):
    root = Path(root).resolve(strict=True)
    output = Path(output)
    if not output.is_absolute() or output.resolve().is_relative_to(root):
        raise ValueError("stage_destination")
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-C", str(root), *args],
            timeout=10, stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_LAZY_FETCH": "1"},
        )

    if git("rev-parse", "--verify", SOURCE + "^{tree}").strip().decode() != TREE:
        raise ValueError("stage_tree_mismatch")
    rows = git("ls-tree", "-rlz", "--full-tree", TREE, "--", WEB).split(b"\0")
    if rows[-1] != b"" or not 1 < len(rows) <= CAP_FILES + 1:
        raise ValueError("stage_source_inventory")
    entries, total = {}, 0
    for row in rows[:-1]:
        metadata, name = row.decode("ascii").split("\t", 1)
        fields = metadata.split()
        if len(fields) != 4 or fields[:2] not in (["100644", "blob"], ["100755", "blob"]):
            raise ValueError("stage_nonregular_source")
        if not name.startswith(WEB):
            raise ValueError("stage_source_outside_web")
        name = name[len(WEB):]
        # Documentation only. It must never become an environment input.
        if name == ".env.example":
            continue
        if (len(name) >= 500 or not FILE.fullmatch(name) or name in entries
                or any(p in ("", ".", "..", ".git", ".next", "node_modules") for p in name.split("/"))
                or name.rsplit("/", 1)[-1].startswith((".env", ".npmrc"))):
            raise ValueError("stage_unexpected_path")
        oid, size = fields[2], int(fields[3])
        total += size
        if (not re.fullmatch("[0-9a-f]{40}", oid)
                or not 0 <= size <= CAP_MEMBER or total > CAP_TOTAL):
            raise ValueError("stage_source_budget")
        entries[name] = (oid, size)
    if (any(entries.get(name, ("", 0))[0] != oid for name, oid in PINNED.items())
            or {p for p in entries if p.startswith("next.config.")} != {"next.config.js"}):
        raise ValueError("stage_config_mismatch")

    output.mkdir(mode=0o700, exist_ok=False)
    try:
        recorded = {}
        web = output / "web"
        web.mkdir()
        for name, (oid, size) in sorted(entries.items()):
            raw = git("cat-file", "blob", oid)
            actual = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            if len(raw) != size or actual != oid:
                raise ValueError("stage_blob_mismatch")
            path = web / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(raw)
            recorded[name] = hashlib.sha256(raw).hexdigest()
        with (output / "source-inventory.json").open("x", encoding="ascii") as out:
            json.dump({"schema": "nico.typegen-staged-web.v1", "commit": SOURCE,
                       "tree": TREE, "web_files": recorded}, out, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True)
            out.write("\n")
    except BaseException:
        shutil.rmtree(output)
        raise


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: stage_owned_typegen_source.py NICO_CHECKOUT NEW_ABSOLUTE_STAGE")
    try:
        stage(*sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Exact NICO TypeScript staging did not qualify") from None
