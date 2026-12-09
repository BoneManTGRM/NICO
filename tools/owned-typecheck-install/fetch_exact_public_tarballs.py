"""Prepare only the reviewed lock's npm blobs; never install or run a package."""
import argparse
import base64
import hashlib
import http.client
import json
from pathlib import Path
import ssl
import tempfile
import time
from urllib.parse import urlsplit

from verify_frontend_cache import LIMIT, object_set, verify


def stage(lock, destination):
    raw = lock.read_bytes()
    targets = object_set(raw)
    choices = json.loads(raw)["packages"]
    destination.mkdir(mode=0o700, exist_ok=False, parents=False)
    total = 0
    finish = time.monotonic() + 180
    tls = ssl.create_default_context()
    for digest, names in sorted(targets.items()):
        # Only the exact lock-reviewed HTTPS registry object is allowed;
        # redirects, alternate registries, and any credential are rejected.
        e = choices[names[0]]
        url = urlsplit(e["resolved"])
        if (time.monotonic() >= finish or url.scheme != "https" or url.netloc != "registry.npmjs.org"
                or not url.path.startswith("/") or not url.path.endswith(".tgz") or url.query or url.fragment
                or base64.b64decode(e["integrity"][7:], validate=True).hex() != digest):
            raise ValueError("public dependency origin or deadline outside review")
        conn = http.client.HTTPSConnection("registry.npmjs.org", timeout=10, context=tls)
        path = destination.joinpath("_cacache","content-v2","sha512",digest[:2],digest[2:4],digest[4:])
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            conn.request("GET", url.path, headers={"Accept-Encoding":"identity"})
            r = conn.getresponse()
            if r.status != 200 or r.getheader("Content-Encoding", "identity") != "identity":
                raise ValueError("reviewed dependency unavailable without redirect")
            remaining = min(128 << 20, LIMIT - total)
            sha = hashlib.sha512()
            size = 0
            with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
                while data := r.read(min(1 << 20, remaining + 1 - size)):
                    size += len(data)
                    if size > remaining or time.monotonic() >= finish:
                        raise ValueError("dependency transfer exceeds bound")
                    sha.update(data)
                    tmp.write(data)
                if size <= 0 or sha.hexdigest() != digest:
                    raise ValueError("dependency integrity mismatch")
                tmp.flush()
                tmp.seek(0)
                with path.open("xb") as out:
                    while data := tmp.read(1 << 20):
                        out.write(data)
            total += size
        finally:
            conn.close()
    if verify(destination, targets) != total:
        raise ValueError("staged cache readback mismatch")
    return len(targets), total


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("lock", type=Path)
    p.add_argument("destination", type=Path)
    a = p.parse_args()
    try:
        count, total = stage(a.lock, a.destination)
    except (ValueError, OSError, KeyError, http.client.HTTPException):
        print("Reviewed public npm dependency staging did not complete.")
        return 1
    print(json.dumps({"verified_objects":count,"verified_bytes":total,
                      "offline_install_verified":False,"compiler_qualified":False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
