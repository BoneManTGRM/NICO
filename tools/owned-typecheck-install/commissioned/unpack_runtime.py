"""Materialize only previously digest-verified producer inputs as data."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import tarfile

NODE_ARCHIVE = "4f2b175a6d53a5c617a80dba2676238a0688cef28c6da4eba35c7d844e66fcfb"
NPM_ARCHIVE = "c8c61ba0fa0ab3b5120efd5ba97fdaf0e0b495eef647a97c4413919eda0a878b"
NODE_BIN = "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
NPM_TREE = "a191c38b19905ee1031e134cebe8201f0d6b4e98f119bc908ea16c963ddc878c"

def need(condition):
    if not condition:
        raise ValueError("owned_runtime_archive_mismatch")

def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()

def unpack(node, npm, output):
    need(output.is_absolute() and not output.exists() and not output.is_symlink()
         and sha(node) == NODE_ARCHIVE and sha(npm) == NPM_ARCHIVE)
    root = output / "npm"
    root.mkdir(parents=True, mode=0o700, exist_ok=False)
    with tarfile.open(node, "r:xz") as archive:
        members = [m for m in archive if m.name == "node-v24.22.3-linux-x64/bin/node"]
        need(len(members) == 1 and members[0].isfile() and 0 < members[0].size <= 192 * 1024**2)
        binary = output / "node"
        with binary.open("xb") as dest:
            dest.write(archive.extractfile(members[0]).read())
        binary.chmod(0o555)
    need(sha(binary) == NODE_BIN)
    pins = {}
    with tarfile.open(npm, "r:gz") as archive:
        for member in archive:
            if member.isdir():
                continue
            path = PurePosixPath(member.name)
            need(member.isfile() and not path.is_absolute() and member.name.startswith("package/")
                 and all(p not in ("", ".", "..") for p in member.name.split("/"))
                 and 0 <= member.size <= 4 * 1024**2 and member.name not in pins)
            dest = root.joinpath(*path.parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as file:
                file.write(archive.extractfile(member).read())
            dest.chmod(0o444)
            pins[member.name] = sha(dest)
    encoded = json.dumps(pins, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    need(len(pins) == 1924 and hashlib.sha256(encoded).hexdigest() == NPM_TREE)
    for p in sorted(root.rglob("*"), key=lambda n: len(n.parts), reverse=True):
        if p.is_dir():
            p.chmod(0o555)
    root.chmod(0o555)
    output.chmod(0o555)

if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: unpack_runtime.py NODE_ARCHIVE NPM_ARCHIVE NEW_OUTPUT")
    try:
        unpack(*(Path(p) for p in sys.argv[1:]))
    except (OSError, ValueError, tarfile.TarError):
        raise SystemExit("Owned runtime did not qualify") from None
