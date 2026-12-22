"""Trusted-host inventory of an unstarted, mount-free pinned image snapshot."""
from hashlib import sha256
import io
import os
from pathlib import PurePosixPath
import stat
import tarfile

from guarded_launcher import IMAGE_PIN

MAX_IMAGE_BYTES = 192 * 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
LIBDIRS = (PurePosixPath("usr/lib"), PurePosixPath("usr/lib64"))


def _path(value):
    raw = value.removeprefix("./").removesuffix("/")
    p = PurePosixPath(raw)
    if (not raw or len(raw) > 1024 or p.is_absolute() or str(p) != raw
            or any(c in raw for c in ("\\", "\r", "\n", "\0"))
            or any(part in {".", ".."} for part in p.parts)):
        raise ValueError("image-inventory-path")
    return p


def _in_library_tree(p):
    return any(p != lib and p.is_relative_to(lib) for lib in LIBDIRS)


def digest_image_libraries(snapshot_path, trusted_record, image_id):
    """Read, never execute: capture via an inspected, never-started container.

    The caller verifies the local RepoDigest/platform and snapshot source
    before exporting. Never accept a snapshot from a fixture container.
    """
    if (trusted_record.get("repo_digest") != IMAGE_PIN
            or trusted_record.get("image_id") != image_id
            or trusted_record.get("state") != "created"
            or trusted_record.get("mounts") != []
            or trusted_record.get("network_mode") != "none"
            or trusted_record.get("snapshot_status") != "success"):
        raise ValueError("image-inventory-source")
    fd = os.open(snapshot_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_IMAGE_BYTES:
            raise ValueError("image-inventory-size")
        data = stream.read(st.st_size + 1)
    if len(data) != st.st_size:
        raise ValueError("image-inventory-truncated")
    seen = set()
    files = {}
    aliases = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as bundle:
        for index, item in enumerate(bundle, 1):
            if index > 60000 or item.size < 0 or item.size > MAX_IMAGE_BYTES:
                raise ValueError("image-inventory-entry-budget")
            if item.isdir() and item.name in {".", "./"}:
                continue
            path = _path(item.name)
            if not _in_library_tree(path):
                continue
            absolute = "/" + str(path)
            if absolute in seen:
                raise ValueError("image-inventory-duplicate")
            seen.add(absolute)
            if item.isdir() or item.issym():
                # The child checks the resolved target. Symbolic link names
                # are not independent artifact identities.
                continue
            if item.islnk():
                canonical = _path(item.linkname)
                if not _in_library_tree(canonical):
                    raise ValueError("image-inventory-link-outside")
                aliases[absolute] = "/" + str(canonical)
                continue
            if not item.isreg() or item.sparse or item.size > MAX_FILE_BYTES:
                raise ValueError("image-inventory-unsupported-file")
            source = bundle.extractfile(item)
            if source is None:
                raise ValueError("image-inventory-missing-stream")
            with source:
                lead = source.read(4)
                if lead != b"\x7fELF":
                    continue
                digest = sha256(lead)
                total = len(lead)
                while block := source.read(65536):
                    total += len(block)
                    if total > item.size:
                        raise ValueError("image-inventory-invalid-size")
                    digest.update(block)
                if total != item.size:
                    raise ValueError("image-inventory-incomplete-file")
                files[absolute] = {"kind": "elf-regular", "sha256": digest.hexdigest()}
    for alias, target in aliases.items():
        if target in files:
            files[alias] = dict(files[target])
        elif target not in seen or target in aliases:
            raise ValueError("image-inventory-unresolved-link")
    if not files:
        raise ValueError("image-inventory-empty")
    return {"identity": IMAGE_PIN, "elf_files": files}


def snapshot_existing_image(directory, lease):
    """Called only inside the approved one-shot comparison; cache-only."""
    from pathlib import Path
    from guarded_launcher import CONTAINER, _cli, _image, _inspect

    lease.require_current("production", "baseline")
    # This exact V6 workflow must disclose one possible pinned image pull
    # in the externally approved push. There is no alternate image or retry.
    _, state = _cli(["image", "inspect", IMAGE_PIN], 256 * 1024, 12, allowed_exit=(0, 1))
    if state == 1:
        lease.require_current("production", "baseline")
        _cli(["pull", "--platform", "linux/amd64", IMAGE_PIN], 64 * 1024, 90)
    image_id = _image(12)
    directory = Path(directory).resolve(strict=True)
    if not directory.is_dir() or stat.S_IMODE(directory.stat().st_mode) != 0o700:
        raise ValueError("image-inventory-private-directory")
    name = "nico-v87-reference-" + os.urandom(16).hex()
    target = directory / (name + ".tar")
    try:
        out, _ = _cli(["create", "--name", name, "--pull", "never", "--network", "none",
                       "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                       "--log-driver", "none", "--entrypoint", "/bin/false", image_id], 256, 12)
        cid = out.decode("ascii").strip()
        if not CONTAINER.fullmatch(cid):
            raise ValueError("image-inventory-created-id")
        row = _inspect(["container", "inspect", cid], 12)
        config = row["HostConfig"]
        if (row.get("Image") != image_id or row.get("Name") != "/" + name or row.get("Id") != cid
                or row.get("State", {}).get("Status") != "created" or row.get("Mounts") != []
                or config.get("NetworkMode") != "none" or config.get("ReadonlyRootfs") is not True
                or config.get("Privileged") is not False
                or row.get("Config", {}).get("Entrypoint") != ["/bin/false"]):
            raise ValueError("image-inventory-container-drift")
        # This archives image bytes only; never starts either reference or
        # fixture. A bounded pipe keeps the daemon from selecting an output path.
        raw, _ = _cli(["export", cid], MAX_IMAGE_BYTES, 30)
        with target.open("xb") as output:
            output.write(raw)
        del raw
        after = _inspect(["container", "inspect", cid], 12)
        if (after.get("Id") != cid or after.get("Image") != image_id
                or after.get("State", {}).get("Status") != "created" or after.get("Mounts") != []):
            raise ValueError("image-inventory-snapshot-drift")
        receipt = {"repo_digest": IMAGE_PIN, "image_id": image_id, "state": "created", "mounts": [],
                   "network_mode": "none", "snapshot_status": "success"}
        return digest_image_libraries(target, receipt, image_id)
    finally:
        target.unlink(missing_ok=True)
        _cli(["rm", "--force", name], 256, 12, allowed_exit=(0, 1))
        out, _ = _cli(["container", "ls", "--all", "--quiet",
                       "--filter", f"name=^/{name}$"], 256, 12)
        if out.strip():
            raise ValueError("image-inventory-cleanup-unconfirmed")
