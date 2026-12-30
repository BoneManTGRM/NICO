"""Install only the digest-bound release wheel. No version fallback."""
from hashlib import sha256
from importlib import metadata
import json
import os
import re
from pathlib import Path
from time import monotonic
import subprocess
import sys
import tempfile
import zipfile

# Stable 13.0.0 + reviewed backport of f1d7ae17507a9131ee5f7599dd045a6ef4d40e08.
if __package__:
    from .ordinary_pdf_comparison_v6.pillow_asset import WHEEL, DIGEST, fetch
else:
    from ordinary_pdf_comparison_v6.pillow_asset import WHEEL, DIGEST, fetch

REQUIREMENTS = "8c48074c02c92f1e11d6c89dcbbeb9428ef346fc7c57148922a3bf893c089936"
LOCK = Path(__file__).with_name("qualified-runtime.lock")
LOCK_DIGEST = "932438babc6f2fc31cf27335bc93b45a112f01a4eec35c02343280424938e323"


def require(ok):
    if not ok:
        raise ValueError("qualified runtime binding rejected")


def verified(path, digest):
    require(path.is_file() and not path.is_symlink())
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest)
    return raw


def verify_install(archive):
    verified(archive, DIGEST)
    dist, = metadata.distributions(name="pillow")
    origin = json.loads(dist.read_text("direct_url.json") or "{}")
    require(dist.version == "13.0.0" and origin["archive_info"]["hashes"]["sha256"] == DIGEST)
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            if entry.is_dir() or entry.filename.endswith(".dist-info/RECORD"):
                continue
            installed = Path(dist.locate_file(entry.filename))
            require(not installed.is_symlink() and installed.read_bytes() == z.read(entry))
    from PIL import Image, _imaging
    for module in (Image, _imaging):
        path = Path(module.__file__)
        require(path == dist.locate_file("PIL/" + path.name))


def audit_constraints(archive):
    """Constrain pip-audit's tool bootstrap and independent requirements dry run."""
    require(os.environ.get("_PIP_IN_BUILD_IGNORE_CONSTRAINTS") != "1")
    require(not any(c.isspace() for c in str(archive)))
    requirements = verified(Path("requirements.txt"), REQUIREMENTS).decode("ascii").splitlines()
    require(requirements.count("pillow==13.0.0") == 1)
    pins = {}
    for line in verified(LOCK, LOCK_DIGEST).decode("ascii").splitlines():
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([0-9]+(?:\.[0-9]+)*) --hash=sha256:[a-f0-9]{64}", line)
        require(match is not None)
        name = re.sub(r"[-_.]+", "-", match[1].lower())
        require(name not in pins and name != "pillow")
        pins[name] = match[2]
    require(len(pins) == 62 and {"pip", "wheel", "setuptools", "packaging"} <= pins.keys())
    # Constraints are not roots. Do not pass the hashed install lock as a
    # requirements file or enable hash mode on unpinned requirements.txt.
    with (archive.parent / "audit-constraints.txt").open("x", encoding="ascii") as out:
        for name, version in sorted(pins.items()):
            print(f"{name}=={version}", file=out)
        print(f"pillow @ {archive.as_uri()}#sha256={DIGEST}", file=out)


def install(archive):
    verified(archive, DIGEST)
    verified(LOCK, LOCK_DIGEST)
    verified(Path("requirements.txt"), REQUIREMENTS)
    pip = [sys.executable, "-I", "-m", "pip", "--disable-pip-version-check"]
    with tempfile.TemporaryDirectory() as tmp:
        lock = Path(tmp) / "install.txt"
        lock.write_text(LOCK.read_text() + archive.as_uri() + " --hash=sha256:" + DIGEST + "\n")
        subprocess.run([*pip, "install", "--no-cache-dir", "--require-hashes", "--only-binary=:all:",
                        "--force-reinstall", "-r", str(lock)], check=True)
    subprocess.run([*pip, "check"], check=True)


if __name__ == "__main__":
    _, operation, directory = sys.argv
    archive = Path(directory).absolute() / WHEEL
    require(operation in ("install", "verify", "constraints") and sys.implementation.cache_tag == "cpython-311")
    if operation == "install":
        archive.parent.mkdir(mode=0o700, exist_ok=False)
        try:
            data = fetch(monotonic() + 60)
        except Exception:
            raise SystemExit("Release wheel unavailable or unverified") from None
        with archive.open("xb") as output:
            output.write(data)
        install(archive)
    verify_install(archive)
    if operation == "constraints":
        audit_constraints(archive)
    print("verified Pillow wheel sha256=" + DIGEST)
