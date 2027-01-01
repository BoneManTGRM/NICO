"""One guarded Actions run only: fetch exact public inputs, never execute them."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from runtime_receipt import PYTHON_ARCHIVE, PYTHON_ARCHIVE_SHA
from wheel_pins import BACKPORT, HISTORICAL, WHEELS
import pillow_asset

_PUBLIC = {k: v for k, v in (HISTORICAL | WHEELS).items() if k != BACKPORT}

PYTHON_URL = (
    "https://github.com/actions/python-versions/releases/download/"
    "3.11.18-40260280589/" + PYTHON_ARCHIVE
)
ARCHIVE_MIRRORS = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})
LIMIT_WHEEL = 64 * 1024 * 1024
LIMIT_TOTAL = 512 * 1024 * 1024
LIMIT_JSON = 2 * 1024 * 1024


def _url(url, hosts, *, query=False):
    p = urlsplit(url)
    if (p.scheme != "https" or p.hostname not in hosts or p.port not in (None, 443)
            or p.username or p.password or p.fragment or not p.path.startswith("/")
            or not query and p.query
            or "\\" in p.path or any(part in (".", "..") for part in unquote(p.path).split("/"))):
        raise ValueError("comparison-input-url")
    return p


class _ExactRedirect(HTTPRedirectHandler):
    def __init__(self, start, allowed):
        self.start, self.allowed, self.followed = start, allowed, False

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.followed or req.full_url != self.start or code not in (301, 302, 303, 307, 308):
            raise ValueError("comparison-input-redirect")
        _url(newurl, self.allowed, query=True)
        self.followed = True
        # New public request, never inherit headers, auth, proxy or cookies.
        return Request(newurl, headers={"Accept-Encoding": "identity"})


def _read(url, hosts, *, limit, deadline, redirects=frozenset()):
    _url(url, hosts)
    handler = _ExactRedirect(url, redirects)
    opener = build_opener(ProxyHandler({}), HTTPSHandler(), handler)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("comparison-input-deadline")
    req = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "NICO-exact-pdf-inputs"})
    with opener.open(req, timeout=min(12, remaining)) as response:
        _url(response.geturl(), hosts | redirects, query=bool(redirects))
        if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
            raise ValueError("comparison-input-response")
        length = response.headers.get("Content-Length")
        if length is not None and (not length.isdigit() or int(length) > limit):
            raise ValueError("comparison-input-content-length")
        data = bytearray()
        while True:
            if monotonic() >= deadline:
                raise TimeoutError("comparison-input-deadline")
            block = response.read(min(65536, limit - len(data) + 1))
            if not block:
                break
            data.extend(block)
            if len(data) > limit:
                raise ValueError("comparison-input-size")
        if not data or length is not None and len(data) != int(length):
            raise ValueError("comparison-input-incomplete")
        return bytes(data)


def _wheel(filename, deadline):
    distribution, version, *_ = filename.removesuffix(".whl").split("-")
    metadata = json.loads(_read(
        "https://pypi.org/pypi/" + quote(distribution, safe="") + "/" + quote(version, safe="") + "/json",
        {"pypi.org"}, limit=LIMIT_JSON, deadline=deadline,
    ))
    rows = [o for o in metadata["urls"] if o.get("filename") == filename]
    if len(rows) != 1:
        raise ValueError("comparison-input-wheel-identity")
    row = rows[0]
    size = row.get("size")
    if (row.get("packagetype") != "bdist_wheel" or row.get("yanked") is not False
            or row.get("digests", {}).get("sha256") != _PUBLIC[filename]
            or type(size) is not int or not 0 < size <= LIMIT_WHEEL):
        raise ValueError("comparison-input-wheel-metadata")
    host = {"files.pythonhosted.org"}
    path = _url(row["url"], host).path
    if not path.startswith("/packages/") or unquote(path.rsplit("/", 1)[-1]) != filename:
        raise ValueError("comparison-input-wheel-url")
    raw = _read(row["url"], host, limit=size, deadline=deadline)
    if len(raw) != size or sha256(raw).hexdigest() != _PUBLIC[filename]:
        raise ValueError("comparison-input-wheel-digest")
    return filename, raw


def _save(root, name, data):
    fd = os.open(root / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o400)
    with os.fdopen(fd, "wb") as sink:
        sink.write(data)


def collect_inputs(lease, python_dir, wheel_dir, history_dir):
    """Caller must bind the exact approval to all bytes and enforce job deadline."""
    lease.require_current("production", "baseline")
    python_dir, wheel_dir = (Path(p).resolve(strict=True) for p in (python_dir, wheel_dir))
    if python_dir == wheel_dir or any(not p.is_dir() or any(p.iterdir()) for p in (python_dir, wheel_dir)):
        raise ValueError("comparison-input-dirs")
    if history_dir in (python_dir, wheel_dir) or any(history_dir.iterdir()):
        raise ValueError("comparison-history-dir")
    deadline = monotonic() + 180
    backport = pillow_asset.fetch(min(deadline, monotonic() + 60))
    if BACKPORT != pillow_asset.WHEEL or sha256(backport).hexdigest() != WHEELS[BACKPORT]:
        raise ValueError("comparison-input-wheel-digest")
    _save(wheel_dir, BACKPORT, backport)
    raw = _read(PYTHON_URL, {"github.com"}, limit=128 * 1024 * 1024,
                deadline=deadline, redirects=ARCHIVE_MIRRORS)
    if sha256(raw).hexdigest() != PYTHON_ARCHIVE_SHA:
        raise ValueError("comparison-input-cpython-digest")
    _save(python_dir, PYTHON_ARCHIVE, raw)
    total = len(raw) + len(backport) + 703124  # Reserve the pinned SQLite package.
    del raw
    with ThreadPoolExecutor(max_workers=4) as pool:
        # Limit outstanding responses; do not queue or retain a full wheel set.
        pending = sorted(_PUBLIC)
        for start in range(0, len(pending), 4):
            lease.require_current("production", "baseline")
            for filename, data in pool.map(lambda n: _wheel(n, deadline), pending[start:start + 4]):
                total += len(data)
                if total > LIMIT_TOTAL:
                    raise ValueError("comparison-input-total-budget")
                if filename in WHEELS:
                    _save(wheel_dir, filename, data)
                if filename in HISTORICAL:
                    _save(history_dir, filename, data)
    if {p.name for p in history_dir.iterdir()} != set(HISTORICAL):
        raise ValueError("comparison-history-closure")
    if {p.name for p in wheel_dir.iterdir()} != set(WHEELS):
        raise ValueError("comparison-input-wheel-closure")


# Ubuntu Noble amd64 libsqlite3-0 3.45.1-1ubuntu2.12. The package digest
# comes from the signed Packages inventory, not the CI runner's local lib.
SQLITE_URL = ("https://snapshot.ubuntu.com/ubuntu/20261226T120000Z/pool/main/s/sqlite3/"
              "libsqlite3-0_3.45.1-1ubuntu2.12_amd64.deb")
SQLITE_DEB = "37f8c86a04ede6f07344b78c1d8f49c5af06ceafd74f92f35e9db9275bef9ea4"
SQLITE_ELF = "fa6d79b17cd5245e288746e4de641e1b75bae90e56aa6287866030efb55a59ba"


def stage_sqlite(lease, root, py):
    """Extract one regular member from the pinned data tar. Never install."""
    import io
    import subprocess
    import tarfile

    lease.require_current("production", "baseline")
    data = _read(SQLITE_URL, {"snapshot.ubuntu.com"}, limit=703124,
                 deadline=monotonic() + 20)
    if len(data) != 703124 or sha256(data).hexdigest() != SQLITE_DEB:
        raise ValueError("sqlite-package-identity")
    # dpkg-deb --fsys-tarfile accepts '-' as stdin. Feed the verified bytes
    # directly, with no package scripts, filesystem extraction or apt state.
    result = subprocess.run(
        ["/usr/bin/dpkg-deb", "--fsys-tarfile", "-"], input=data,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
        cwd=root, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, timeout=12,
    )
    if len(result.stdout) != 1495040:
        raise ValueError("sqlite-package-layout")
    with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:") as archive:
        member, = [x for x in archive if x.name == "./usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6"]
        if not member.isreg() or member.sparse or member.size != 1468440:
            raise ValueError("sqlite-library-shape")
        with archive.extractfile(member) as stream:
            blob = stream.read(member.size + 1)
    if len(blob) != 1468440 or sha256(blob).hexdigest() != SQLITE_ELF:
        raise ValueError("sqlite-library-identity")
    # The private tree is sealed and independently read back before launch.
    _save(py / "lib", "libsqlite3.so.0", blob)
    return len(blob), SQLITE_ELF
