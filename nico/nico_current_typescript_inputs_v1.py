"""Digest the protected frontend builder's *actual* compiler inputs. No target code runs here."""
from __future__ import annotations

import argparse
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

if __package__:
    from .nico_ci_typescript_typegen_inputs_v1 import NAMES, REPO, verify_ordinary_inventory
else:
    # Direct stdlib-only invocation in the Node CI job, outside NICO's server bootstrap.
    if __name__ == "__main__":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from nico_ci_typescript_typegen_inputs_v1 import NAMES, REPO, verify_ordinary_inventory

SCHEMA = "nico.current-typescript-inputs.v1"
WEB = "apps/web/"
# The original accepted TypeScript inventory includes four target-side files
# independently of the producer revision used to verify the protected job.
TARGET_PROVENANCE = (".github/workflows/node.js.yml", "scripts/run_phase9_node_scanners.py",
                     "scripts/nico_ci_typescript_check.cjs", "nico/nico_ci_typescript_evidence_v1.py")
GENERATED = WEB + ".next/types/"
PACKAGE = WEB + ".next/package.json"
DEPS = WEB + "node_modules/"
LIB = "@compiler/lib/"
COMPILER_PACKAGE = "@compiler/package.json"
MAX_FILE = 8 << 20
MAX_BYTES = 32 << 20
MAX_FILES = 12000
STEP = "Confirm protected TypeScript inputs "
COMMISSION_STEP = "Confirm commissioned TypeScript inputs "


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def fingerprint(value):
    return digest(canonical(value))


def is_sha(value, size):
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{size}}}", value) is not None


def safe_path(name):
    return (isinstance(name, str) and 0 < len(name) < 1024 and name.isascii()
            and not re.search(r"[\x00-\x1f\x7f\\]", name)
            and all(part not in {"", ".", ".."} for part in name.split("/")))


def git(root, *args):
    return subprocess.check_output(("git", "--no-replace-objects", *args), cwd=root,
                                   stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)


def read_file(root, name, limit):
    """Do not follow replaced parents or symlinks into unrelated files."""
    require(safe_path(name), "typescript_path_invalid")
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    parts = [*Path(root).absolute().parts[1:], *name.split("/")]
    require(all(p not in {"", ".", ".."} for p in parts), "typescript_root_boundary")
    dirs = [os.open("/", flags | os.O_DIRECTORY)]
    try:
        for part in parts[:-1]:
            dirs.append(os.open(part, flags | os.O_DIRECTORY, dir_fd=dirs[-1]))
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=dirs[-1])
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(fd)
            require(stat.S_ISREG(before.st_mode) and before.st_size <= limit, "typescript_file_boundary")
            raw = stream.read(before.st_size + 1)
            after = os.fstat(fd)
        require(len(raw) == before.st_size and before.st_mtime_ns == after.st_mtime_ns
                and before.st_ctime_ns == after.st_ctime_ns, "typescript_file_changed")
        return raw
    finally:
        for fd in reversed(dirs):
            os.close(fd)


def assessed_sources(root, commit, tree):
    """Read exact web bytes and the complete original TypeScript source inventory."""
    require(is_sha(commit, 40) and is_sha(tree, 40) and git(root, "rev-parse", "HEAD").strip().decode() == commit
            and git(root, "rev-parse", commit + "^{tree}").strip().decode() == tree, "typescript_source_identity")
    rows = git(root, "ls-tree", "-rz", commit, "--", "apps/web", *TARGET_PROVENANCE).split(b"\0")
    require(rows[-1] == b"" and len(TARGET_PROVENANCE) + 1 < len(rows) <= MAX_FILES + 1, "typescript_source_population")
    web, inventory, remaining = {}, {}, MAX_BYTES
    for row in rows[:-1]:
        header, path = row.split(b"\t", 1)
        mode, kind, oid = header.split()
        name = path.decode("ascii")
        require((name.startswith(WEB) or name in TARGET_PROVENANCE) and safe_path(name) and mode in {b"100644", b"100755"}
                and kind == b"blob" and name not in inventory, "typescript_source_boundary")
        data = read_file(root, name, min(remaining, MAX_FILE))
        # Git SHA-1 identifies the tree entry. Content commitments use SHA-256.
        actual = sha1(b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False)
        require(actual.hexdigest() == oid.decode(), "typescript_source_blob_mismatch")
        inventory[name] = digest(data)
        if name.startswith(WEB):
            web[name] = data
        remaining -= len(data)
    require(set(TARGET_PROVENANCE) <= inventory.keys() and web, "typescript_source_population")
    verify_ordinary_inventory(commit, tree, fingerprint(inventory))
    return web, inventory


def diagnostic_population(rows):
    require(isinstance(rows, list) and len(rows) <= 20000, "typescript_diagnostic_population")
    normalized = []
    for row in rows:
        require(isinstance(row, dict) and type(row.get("code")) is int and row["code"] >= 0
                and row.get("category") in {"Error", "Warning", "Suggestion", "Message"}
                and (row.get("file") is None or safe_path(row["file"]))
                and all(row.get(key) is None or type(row[key]) is int and row[key] >= 0 for key in ("start", "length"))
                and isinstance(row.get("message"), str), "typescript_diagnostic_record")
        normalized.append({key: row.get(key) for key in ("code", "category", "file", "start", "length", "message")})
    return normalized


def checked_inputs(native, source):
    """Extract reproducible commitments; never infer a compiler read from a mount."""
    require(native.get("status") == "completed" and native.get("capture_complete") is True
            and native.get("emitted_files") == 0, "typescript_native_capture")
    reads = native["compiler_reads"]
    require(isinstance(reads, dict) and 0 < len(reads) <= MAX_FILES and
            all(safe_path(p) and is_sha(h, 64) for p, h in reads.items()), "typescript_read_population")
    roots = native["root_inputs"]
    program = native["program_inputs"]
    require(isinstance(program, list) and 0 < len(program) <= MAX_FILES, "typescript_program_population")
    filenames = [row["path"] for row in program]
    require(len(set(filenames)) == len(program)
            and all(row["path"] in reads and reads[row["path"]] == row["sha256"] for row in program)
            and isinstance(roots, list) and 0 < len(roots) <= len(program)
            and len(set(roots)) == len(roots) and set(roots) <= set(filenames), "typescript_program_capture")
    generated_rows = native.get("generated_inputs")
    require(isinstance(generated_rows, list) and len(generated_rows) == len(NAMES)
            and all(isinstance(row, dict) and isinstance(row.get("path"), str)
                    and is_sha(row.get("sha256"), 64) for row in generated_rows),
            "typescript_generated_capture")
    generated = {row["path"]: row["sha256"] for row in generated_rows}
    require(set(generated) == {GENERATED + name for name in NAMES}
            and set(generated) <= set(filenames) and all(reads[p] == h for p, h in generated.items()),
            "typescript_generated_capture")
    if PACKAGE in reads:
        generated[PACKAGE] = reads[PACKAGE]
    compiler = native["compiler"]
    for path, hash_ in reads.items():
        if path in source:
            require(source[path] == hash_, "typescript_source_read_mismatch")
        elif path == COMPILER_PACKAGE:
            require(hash_ == compiler["package_sha256"], "typescript_compiler_package_read_mismatch")
        else:
            require(path in generated or path.startswith(DEPS) or
                    (path.startswith(LIB) and path.endswith(".d.ts")), "typescript_read_outside_profile")
    require(native["configuration_sha256"] == reads.get(WEB + "tsconfig.json")
            and native["lockfile_sha256"] == source[WEB + "package-lock.json"]
            and compiler["version"] == "6.0.3" and is_sha(compiler["entry_sha256"], 64)
            and is_sha(compiler["package_sha256"], 64), "typescript_toolchain_identity")
    return {
        "schema": SCHEMA, "web_inventory_sha256": fingerprint(source),
        "lockfile_sha256": native["lockfile_sha256"], "configuration_sha256": native["configuration_sha256"],
        "compiler_version": compiler["version"], "compiler_entry_sha256": compiler["entry_sha256"],
        "compiler_package_sha256": compiler["package_sha256"],
        "generated": generated,
        "material_sha256": fingerprint({p: h for p, h in reads.items() if p not in source}),
        "diagnostics_sha256": fingerprint(diagnostic_population(native["diagnostics"])),
        "roots_sha256": fingerprint(sorted(roots)),
        "program_sha256": fingerprint(sorted(filenames)), "compiler_reads_sha256": fingerprint(reads),
    }


def producer_commitment(producer_sha, producer_tree, inputs, target_sha, target_tree, source_inventory_sha256):
    return fingerprint({"repository": REPO, "producer_commit": producer_sha, "producer_tree": producer_tree,
                        "target_commit": target_sha, "target_tree": target_tree,
                        "source_inventory_sha256": source_inventory_sha256, "inputs": inputs})


def protected_checkout():
    env = os.environ
    require(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_REPOSITORY_ID"] == "1282576027"
            and env["GITHUB_REF"] == "refs/heads/main" and env["GITHUB_REF_PROTECTED"] == "true"
            and env["GITHUB_EVENT_NAME"] in {"push", "workflow_dispatch"}
            and env["GITHUB_WORKFLOW_REF"] == REPO + "/.github/workflows/node.js.yml@refs/heads/main"
            and env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"], "typescript_producer_context")
    root = Path(env["GITHUB_WORKSPACE"]).resolve(strict=True)
    commit = env["GITHUB_SHA"]
    require(is_sha(commit, 40) and git(root, "rev-parse", "HEAD").decode().strip() == commit,
            "typescript_producer_revision")
    return root, commit, git(root, "rev-parse", "HEAD^{tree}").decode().strip()


def explicit_target():
    root, revision, _ = protected_checkout()
    scope = json.loads(os.environ["NICO_REQUESTER_TYPESCRIPT_TARGET"])
    require(os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch" and isinstance(scope, dict)
            and set(scope) == {"producer_commit", "target_commit", "target_tree"}
            and scope["producer_commit"] == revision and is_sha(scope["target_commit"], 40)
            and is_sha(scope["target_tree"], 40) and scope["target_commit"] != revision,
            "typescript_target_not_commissioned")
    return root, scope


def publish_digest(raw_file):
    """Used only after the existing protected frontend job has collected real native output."""
    root, commit, tree = protected_checkout()
    _, inventory = assessed_sources(root, commit, tree)
    source = {p: h for p, h in inventory.items() if p.startswith(WEB)}
    native = json.loads(read_file(raw_file.parent, raw_file.name, MAX_FILE))
    return producer_commitment(commit, tree, checked_inputs(native, source), commit, tree, fingerprint(inventory))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_output", type=Path, nargs="?")
    parser.add_argument("--commission-target", action="store_true")
    options = parser.parse_args()
    try:
        if options.commission_target and options.native_output is None:
            _, target = explicit_target()
            print("target_sha=" + target["target_commit"])
        else:
            require(options.native_output is not None and not options.commission_target, "typescript_producer_arguments")
            print("inputs_sha256=" + publish_digest(options.native_output))
    except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Protected TypeScript input proof unavailable") from None
