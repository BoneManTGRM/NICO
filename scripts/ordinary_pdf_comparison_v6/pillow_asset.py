"""Single immutable NICO release asset. No alternate index, proxy or credentials."""
from hashlib import sha256
from http.client import HTTPSConnection
from time import monotonic

COMMIT = "57510121372261015b6f386c69f691c3c169fe8d"
HOST = "raw.githubusercontent.com"
WHEEL = "pillow-13.0.0-cp311-cp311-manylinux_2_41_x86_64.whl"
DIGEST = "6ecba8f6934c6e55d051a291d0de6ad3581ff77e5ea1df71438252471a818406"
SIZE = 3179908
PATH = f"/BoneManTGRM/NICO/{COMMIT}/artifacts/pillow-13.0.0-6ecba8f6934c/{WHEEL}"


def fetch(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("wheel-deadline")
    conn = HTTPSConnection(HOST, timeout=min(12, remaining))
    try:
        conn.request("GET", PATH, headers={"Accept-Encoding": "identity"})
        with conn.getresponse() as response:
            if (response.status != 200 or response.getheader("Content-Length") != str(SIZE)
                    or response.getheader("Transfer-Encoding") is not None
                    or response.getheader("Content-Encoding", "identity") != "identity"):
                raise ValueError("wheel-response")
            data = bytearray()
            while len(data) < SIZE and monotonic() < deadline:
                chunk = response.read1(min(65536, SIZE - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) != SIZE or monotonic() >= deadline or sha256(data).hexdigest() != DIGEST:
                raise ValueError("wheel-identity")
            return bytes(data)
    finally:
        conn.close()
