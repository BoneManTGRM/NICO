"""Trusted host, private source export only. No candidate code execution."""
from hashlib import sha1
import os
from pathlib import Path, PurePosixPath
import subprocess
import re

OBJECT = re.compile(r"[0-9a-f]{40}", re.ASCII)
PINS = {
    "production": (
        "bb832500af802c18477fbc24eb6577930008a257",
        "dc9e58ff6c2cb33a16f4b815506c5aada771021a",
        "0b8e6bb73b7e8ffa194f09513ca4b55b4fe79236",
        "d126fa61c0c7bb82a806e1ba31e5e59835d8709c",
    ),
    "staging": (
        "164486315ffe153828874ae0598281c2233c02bd",
        "453a88886518fc4ba45b7506894a40a75e10ced0",
        "ce836255dc167bf0811705825cbc3e2a36b019ea",
        "752b4f56b5827ccc5600d4ed6a3e95c46428f170",
    ),
}
TEST = "tests/test_spanish_canonical_report_parity_v87.py"
FIXTURE = "tests/test_v2_premium_report_renderer.py"
GIT_ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
           "GIT_ALLOW_PROTOCOL": ""}

def pinned_manifest(root, role, lease):
    if role == "current":
        # The approved event and independent Qt checkout bind the release.
        sha, tree = lease.launch_sha, lease.tree
        test = "af80d59b41818e3dcdaac4f27e723bc13b2480bf"
        fixture = "752b4f56b5827ccc5600d4ed6a3e95c46428f170"
    else:
        sha, tree, test, fixture = PINS[role]
    def git(*args):
        return subprocess.check_output(
            ["/usr/bin/git", "--no-optional-locks", *args], cwd=root, env=GIT_ENV,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
        )
    if git("rev-parse", "--show-object-format") != b"sha1\n":
        raise ValueError("source-object-format")
    commit = git("cat-file", "commit", sha)
    if (not commit.startswith(("tree " + tree + "\n").encode("ascii"))
            or sha1(b"commit " + str(len(commit)).encode() + b"\0" + commit).hexdigest() != sha):
        raise ValueError("source-commit-tree")
    if role == "current":
        from squash_admission import CANDIDATE_REF, MAIN, MIRROR, PRODUCT, FIXTURES
        if (lease.env["GITHUB_REF"] not in (CANDIDATE_REF, MAIN, MIRROR)
                or git("rev-parse", tree + ":nico").strip() != PRODUCT.encode("ascii")
                or git("rev-parse", tree + ":tests").strip() != FIXTURES.encode("ascii")):
            raise ValueError("release-product-tree")
    raw = git("ls-tree", "-r", "-z", tree)
    if not raw.endswith(b"\0") or len(raw) > 3 * 1024 * 1024:
        raise ValueError("source-manifest-budget")
    entries = {}
    for row in raw[:-1].split(b"\0"):
        entry, pathname = row.split(b"\t", 1)
        mode, kind, oid = entry.decode("ascii").split()
        name = pathname.decode("utf-8")
        if (mode not in {"100644", "100755"} or kind != "blob"
                or not OBJECT.fullmatch(oid) or name in entries):
            raise ValueError("source-manifest-entry")
        entries[name] = (mode, oid)
    if entries.get(TEST) != ("100644", test) or entries.get(FIXTURE) != ("100644", fixture):
        raise ValueError("source-fixture-identity")
    return entries


def export_regular_sources(root, dest, manifest):
    # Manifest came from the exact immutable commit+tree attestation.
    # Private fresh staging directory only; no candidate process can write here.
    root, dest = Path(root).resolve(strict=True), Path(dest)
    if dest.is_symlink() or not dest.is_dir() or any(dest.iterdir()):
        raise ValueError("source-export-target")
    if not 0 < len(manifest) <= 10_000:
        raise ValueError("source-export-count")
    command=["/usr/bin/git","--no-optional-locks","cat-file","--batch"]
    total=0
    with subprocess.Popen(command,cwd=root,env=GIT_ENV,stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as git:
        try:
            for name,(mode,oid) in sorted(manifest.items()):
                relative=PurePosixPath(name)
                if (mode not in {"100644","100755"} or not OBJECT.fullmatch(oid)
                        or relative.is_absolute() or str(relative)!=name
                        or any(x in {"",".","..",".git"} for x in relative.parts)
                        or any(x in name for x in ("\x00","\r","\n","\\"))):
                    raise ValueError("source-export-entry")
                git.stdin.write((oid+"\n").encode("ascii"))
                git.stdin.flush()
                meta=git.stdout.readline(256).decode("ascii").strip().split()
                if len(meta)!=3 or meta[:2]!=[oid,"blob"] or not meta[2].isdigit():
                    raise ValueError("source-object-missing")
                size=int(meta[2])
                total+=size
                if size>32*1024*1024 or total>512*1024*1024:
                    raise ValueError("source-export-budget")
                data=git.stdout.read(size)
                if len(data)!=size or git.stdout.read(1)!=b"\n":
                    raise ValueError("source-object-truncated")
                if sha1(b"blob "+str(size).encode()+b"\x00"+data).hexdigest()!=oid:
                    raise ValueError("source-object-digest")
                out=dest.joinpath(*relative.parts)
                out.parent.mkdir(parents=True,exist_ok=True)
                fd=os.open(out,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,
                           0o555 if mode=="100755" else 0o444)
                with os.fdopen(fd,"wb") as destination:
                    destination.write(data)
            git.stdin.close()
            if git.wait(timeout=15)!=0:
                raise ValueError("source-object-reader-failed")
        finally:
            if git.poll() is None:
                git.kill()
                git.wait(timeout=5)
    return {"regular_files":len(manifest),"bytes":total}
