"""Stage private compiler inputs from the protected NICO build or a commissioned offline lock."""
from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

# This tool also runs in the Node-only protected job. Avoid server package initialization.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "nico"))
import nico_current_typescript_inputs_v1 as proof

# Only these reviewed NICO package/lock/config combinations may load a Next config.
# Selection is by independently hashed source bytes, not by a target-supplied version.
LOCKS = {
    "a74cf1dc5d13b017a7f4b9df46cc5aa2420422ee790350ed93c5930fbe634c01": (
        "d2eeed133b24e637d6135c02671be8bf143129235c504c6592b264d3d1300060",
        {"0ab4898e2ad22fafadf3f779f071f60f76722a026d96e57ec66f6a32098838d8",
         "c406952ecb7a881f22568699d3f4f810baf6775d4a025539ed6b985e3f2a0282"},
        "4332988fcf404a4e6070511e1ce95a7186f24428c9aea8442bf094ea11e779bb"),
    "1ccf1d69310bcd146eefe9e0e297de2966a0d015bac5db66889169456762ebd9": (
        "adf69eeb41cb04bb9e72f052713fbb6ace46ecf49e385b51ccaa69f90f26369a",
        {"c406952ecb7a881f22568699d3f4f810baf6775d4a025539ed6b985e3f2a0282"},
        "79f2c4f390c9e26a0081bd48aae31f1c4add9178b00d1fd96ba3913bfa3dc64f"),
}


def store_profile(root, native, source, profiles):
    inputs = proof.checked_inputs(native, source)
    material = {}
    total = 0
    for path, expected in native["compiler_reads"].items():
        if path in source:
            continue
        if path == proof.COMPILER_PACKAGE:
            origin = proof.DEPS + "typescript/package.json"
        elif path.startswith(proof.LIB):
            origin = proof.DEPS + "typescript/lib/" + path[len(proof.LIB):]
        else:
            origin = path
        raw = proof.read_file(root, origin, min(proof.MAX_FILE, proof.MAX_BYTES - total))
        proof.require(proof.digest(raw) == expected, "typescript_private_material_changed")
        material[path] = raw
        total += len(raw)

    if profiles is None:
        return inputs
    profiles.mkdir(mode=0o755, parents=True, exist_ok=True)
    final = profiles / inputs["web_inventory_sha256"]
    with tempfile.TemporaryDirectory(dir=profiles, prefix=".pending-") as staging:
        ready = Path(staging) / "profile"
        ready.mkdir(mode=0o755)
        for path, raw in material.items():
            file = ready / path
            file.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            file.write_bytes(raw)
            file.chmod(0o444)
        manifest = {"inputs": inputs, "material": {name: proof.digest(raw) for name, raw in material.items()}}
        (ready / "manifest.json").write_bytes(proof.canonical(manifest))
        (ready / "manifest.json").chmod(0o444)
        # A competing publisher cannot partially replace this populated directory.
        try:
            ready.rename(final)
        except OSError as exc:
            if exc.errno not in {errno.EEXIST, errno.ENOTEMPTY}:
                raise
            proof.require(proof.read_file(final, "manifest.json", 2 << 20) == proof.canonical(manifest),
                          "typescript_existing_profile_conflict")
            for path, raw in material.items():
                proof.require(proof.read_file(final, path, len(raw)) == raw, "typescript_existing_material_conflict")
    return inputs


def build_image_profile(candidate, reference, profiles, checker, *, mark=None):
    """Use reviewed generator/config bytes and an owned private copy of the source."""
    if mark is not None:
        mark("reviewed_profile")
    web = candidate / "apps/web"
    source = {}
    for directory, dirs, files in os.walk(web, followlinks=False):
        parent = Path(directory)
        proof.require(all(not (parent / name).is_symlink() for name in dirs), "typescript_build_link")
        for name in files:
            relative = (parent / name).relative_to(candidate).as_posix()
            source[relative] = proof.digest(proof.read_file(candidate, relative, proof.MAX_FILE))
    # Reuse the already installed lock. Only the reviewed Next config can be
    # loaded for type generation. A changed profile needs its own private build.
    locked = LOCKS.get(source.get(proof.WEB + "package-lock.json"))
    if not locked or source.get(proof.WEB + "package.json") != locked[0] or \
            source.get(proof.WEB + "next.config.js") not in locked[1] or source.get(proof.WEB + "tsconfig.json") != locked[2]:
        return None
    proof.require(source[proof.WEB + "package-lock.json"] == proof.digest(
        proof.read_file(reference, proof.WEB + "package-lock.json", 2 << 20)), "typescript_installed_lock")
    proof.require(all(not ({".git", ".next", "node_modules"} & set(path.split("/"))) for path in source),
                  "typescript_source_namespace")
    # Restrict Next's discovery to the reviewed configuration and exact app
    # sources. In particular no target lifecycle, instrumentation or build script
    # is invoked. The real producer commitment must still match the output.
    modules = reference / "apps/web/node_modules"
    node = Path(shutil.which("node")).resolve(strict=True)
    require_compiler = proof.read_file(modules / "typescript", "lib/typescript.js", 32 << 20)
    proof.require(proof.digest(require_compiler) == "569177652966bd528c319171c7dd22860dbf72bde116cbc4f644f1d02bb12e39",
                  "typescript_unreviewed_compiler")
    environment = {"PATH": os.fspath(node.parent) + os.pathsep + os.defpath, "LANG": "C.UTF-8",
                   "CI": "true", "NEXT_TELEMETRY_DISABLED": "1"}
    with tempfile.TemporaryDirectory() as directory:
        stage = Path(directory)
        for name in source:
            relative = name.removeprefix(proof.WEB)
            if relative.startswith("app/") or relative in {"next.config.js", "tsconfig.json", "next-env.d.ts", "package.json"}:
                dest = stage / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(proof.read_file(candidate, name, proof.MAX_FILE))
        (stage / "node_modules").symlink_to(modules, target_is_directory=True)
        if mark is not None:
            mark("next_type_generation")
        subprocess.run((node, modules / "next/dist/bin/next", "typegen"), cwd=stage, env=environment,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=120)
        if mark is not None:
            mark("generated_member_verification")
        types = web / ".next/types"
        types.mkdir(parents=True)
        generated = stage / ".next/types"
        proof.require(set(os.listdir(generated)) == proof.NAMES, "typescript_generated_member_set")
        for name in sorted(proof.NAMES):
            (types / name).write_bytes(proof.read_file(generated, name, 1 << 20))
        # Framework package metadata comes from a real build with these exact
        # package bytes. Its digest is independently verified if read by tsc.
        if (stage / ".next/package.json").exists():
            (types.parent / "package.json").write_bytes(proof.read_file(stage, ".next/package.json", 4096))
        elif (reference / proof.PACKAGE).exists():
            (types.parent / "package.json").write_bytes(proof.read_file(reference, proof.PACKAGE, 4096))
    # The protected historical payload has finished packaging at this point.
    # Give the standard collector a real (non-symlink) dependency namespace.
    if mark is not None:
        mark("typescript_read_capture")
    modules.rename(web / "node_modules")
    js = "const r=require(process.argv[1]).collectProject(process.argv[2],process.argv[3]);" \
         "const b=JSON.stringify(r);if(Buffer.byteLength(b)>8*1024*1024)process.exit(3);process.stdout.write(b)"
    try:
        native = subprocess.check_output((node, "-e", js, checker, candidate, web / "node_modules/typescript"),
                                         cwd="/", env=environment, stdin=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, timeout=180)
        if mark is not None:
            mark("compiler_evidence_verification")
        return store_profile(candidate, json.loads(native), source, profiles)
    finally:
        (web / "node_modules").rename(modules)


def install_recovered_lock(source_root, reference, cache_root, *, npm_cache=False, mark=None):
    """Seed npm from pre-provisioned bytes only; lock SRI is checked again by offline npm."""
    web = reference / "apps/web"
    web.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        (web / name).write_bytes(proof.read_file(source_root, proof.WEB + name, 2 << 20))
    lock = json.loads((web / "package-lock.json").read_bytes())
    hashes = set()
    for name, entry in lock["packages"].items():
        if not name:
            continue
        # The lock itself is allowlisted. Incompatible optional packages need no archive.
        applicable = all((not entry.get(field)) or (platform not in {v[1:] for v in entry[field] if v.startswith("!")}
                      and (platform in entry[field] or all(v.startswith("!") for v in entry[field])))
                      for field, platform in (("os", "linux"), ("cpu", "x64"), ("libc", "glibc")))
        if applicable:
            proof.require(entry["integrity"].startswith("sha512-") and entry["resolved"].startswith("https://registry.npmjs.org/"),
                          "typescript_recovered_lock")
            hash_ = base64.b64decode(entry["integrity"][7:], validate=True).hex()
            proof.require(len(hash_) == 128, "typescript_archive_integrity")
            hashes.add(hash_)
    proof.require(0 < len(hashes) <= 100, "typescript_archive_count")
    cache = reference / "cache"
    remaining = 256 << 20
    observed = set()
    if npm_cache:
        members = {"_cacache/content-v2/sha512/" + h[:2] + "/" + h[2:4] + "/" + h[4:]: h for h in hashes}
    else:
        members = {p.name: None for p in cache_root.iterdir() if p.name.endswith(".tgz")}
        proof.require(0 < len(members) <= 256, "typescript_archive_population")
    for name, expected in sorted(members.items()):
        raw = proof.read_file(cache_root, name, min(128 << 20, remaining))
        hash_ = hashlib.sha512(raw).hexdigest()
        if expected is not None:
            proof.require(hash_ == expected, "typescript_cache_content_integrity")
        remaining -= len(raw)
        if hash_ not in hashes or hash_ in observed:
            continue
        observed.add(hash_)
        file = cache / "_cacache/content-v2/sha512" / hash_[:2] / hash_[2:4] / hash_[4:]
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(raw)
    proof.require(observed == hashes, "typescript_locked_archive_missing")
    node = Path(shutil.which("node")).resolve(strict=True)
    npm = Path(shutil.which("npm")).resolve(strict=True)
    # Do not inherit host npm settings (registry overrides, workspace choices,
    # or install layout). The staged project contains only the two manifests.
    user_config = reference / "npm-user.empty"
    global_config = reference / "npm-global.empty"
    for config in (user_config, global_config):
        with config.open("xb"):
            pass
        config.chmod(0o400)
    env = {"PATH": str(node.parent) + os.pathsep + os.defpath, "HOME": str(reference),
           "CI": "true", "LANG": "C.UTF-8", "NPM_CONFIG_UPDATE_NOTIFIER": "false"}
    if mark is not None:
        mark("npm_offline_install")
    subprocess.run((node, npm, "ci", "--offline", "--ignore-scripts", "--no-fund", "--no-audit",
                    "--fetch-retries=0", "--cache", cache, "--userconfig", user_config,
                    "--globalconfig", global_config), cwd=web, env=env, check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)


def prepare_from_archives(target, commit, tree, archives, profiles, checker, *, npm_cache=False, mark=None):
    if mark is not None:
        mark("exact_source_inventory")
    source, inventory = proof.assessed_sources(target, commit, tree)
    proof.require(proof.digest(source[proof.WEB + "package-lock.json"]) in LOCKS, "typescript_locked_profile")
    with tempfile.TemporaryDirectory() as tmp:
        candidate, reference = Path(tmp) / "source", Path(tmp) / "locked"
        for name, raw in source.items():
            path = candidate / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        if mark is not None:
            mark("offline_cache_seed")
        install_recovered_lock(candidate, reference, archives, npm_cache=npm_cache, mark=mark)
        inputs = build_image_profile(candidate, reference, profiles, checker, mark=mark)
        proof.require(inputs is not None, "typescript_target_profile_unsupported")
        return inputs, proof.fingerprint(inventory)


def commissioned_inputs():
    root, scope = proof.explicit_target()
    _, producer, producer_tree = proof.protected_checkout()
    target = root / ".nico-ts-target"
    commit, tree = scope["target_commit"], scope["target_tree"]
    # setup-node restores NICO's existing lock-keyed cache. A cache miss cannot
    # fall through to registry access. Read only the lock's content objects.
    proof.require(os.environ.get("NICO_SETUP_NODE_CACHE_HIT") == "true", "typescript_lock_cache_not_restored")
    npm = Path(shutil.which("npm")).resolve(strict=True)
    cache_path = subprocess.check_output((npm, "config", "get", "cache"), cwd=root,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, timeout=10).strip()
    cache = Path(cache_path)
    proof.require(cache.is_absolute() and cache.resolve(strict=True) == cache, "typescript_cache_path")
    inputs, inventory_sha256 = prepare_from_archives(target, commit, tree, cache, None,
                                       root / "scripts/nico_ci_typescript_check.cjs", npm_cache=True)
    return proof.producer_commitment(producer, producer_tree, inputs, commit, tree, inventory_sha256)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--profiles", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--native-output", type=Path, help="typescript.log from the private protected post-build capture")
    mode.add_argument("--image-reference", type=Path)
    mode.add_argument("--recovered-archives", type=Path, help="private directory of already recovered .tgz archives")
    mode.add_argument("--commission", action="store_true")
    parser.add_argument("--checker", type=Path)
    args = parser.parse_args()
    if args.commission:
        proof.require(not any((args.source, args.profiles, args.checker)), "typescript_commission_arguments")
        print("inputs_sha256=" + commissioned_inputs())
        return
    proof.require(args.source is not None and args.profiles is not None, "typescript_profile_arguments")
    root = args.source.resolve(strict=True)
    if args.image_reference:
        packaged = build_image_profile(root, args.image_reference, args.profiles, args.checker)
        if packaged is None and os.environ.get("NICO_REQUIRE_OWNED_TYPESCRIPT_PROFILE") == "1":
            raise ValueError("required_current_typescript_image_profile_missing")
        return
    commit = proof.git(root, "rev-parse", "HEAD").decode().strip()
    tree = proof.git(root, "rev-parse", "HEAD^{tree}").decode().strip()
    if args.recovered_archives:
        checker = Path(__file__).resolve().parents[2] / "scripts/nico_ci_typescript_check.cjs"
        prepare_from_archives(root, commit, tree, args.recovered_archives, args.profiles, checker)
        return
    _, inventory = proof.assessed_sources(root, commit, tree)
    source = {name: value for name, value in inventory.items() if name.startswith(proof.WEB)}
    native = proof.read_file(args.native_output.parent, args.native_output.name, proof.MAX_FILE)
    store_profile(root, json.loads(native), source, args.profiles)


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError):
        raise SystemExit("Protected TypeScript inputs unavailable") from None
