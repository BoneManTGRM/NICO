"""Single cold TLS observation. Never a requester admission or HTTP server."""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import signal
import socket
import ssl
import stat
import time

ROOT = Path("/run/nico/requester")
HOST = "requester.nicoaudit.com"
FIXED = {
    "LC_ALL": "C.UTF-8",
    "RAILWAY_PROJECT_ID": "4b5ff41e-ec40-486c-8461-83475ffa90a9",
    "RAILWAY_ENVIRONMENT_ID": "760805be-2eb2-4ef4-a476-5e10def95786",
    "RAILWAY_SERVICE_ID": "d9d51992-d34a-4348-a83d-1f760faaa6a8",
    "NICO_REQUESTER_TLS_QUALIFY": "1",
}
DYNAMIC = ("RAILWAY_DEPLOYMENT_ID", "RAILWAY_REPLICA_ID", "RAILWAY_GIT_COMMIT_SHA",
           "RAILWAY_TCP_PROXY_DOMAIN", "RAILWAY_TCP_PROXY_PORT", "RAILWAY_TCP_APPLICATION_PORT")
PROOFS = ("settlement", "recovery", "cutover", "publication", "holds", "route",
          "custody", "instrumentation", "approval", "nonce", "chain_sha256")


def need(ok):
    if not ok:
        raise ValueError()


def pin(value, length=64):
    need(type(value) is str and re.fullmatch("[0-9a-f]{%d}" % length, value)
         and value != "0" * length)


def secure_file(name, owner, mode, limit):
    path = ROOT / name
    info = path.lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
         and stat.S_IMODE(info.st_mode) == mode and 0 < info.st_size <= limit
         and os.statvfs(path).f_flag & os.ST_RDONLY)
    return path


def policy():
    # Immutable operator mount, never an app-supplied variable or app-writable pin.
    need(os.getuid() == os.geteuid() == 10001)
    need(set(os.environ) == set(FIXED).union(DYNAMIC))
    need(all(os.environ[k] == v for k, v in FIXED.items()))
    for path in (ROOT, *ROOT.parents):
        st = path.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022
             and not os.access(path, os.W_OK))
    need(os.statvfs(ROOT).f_flag & os.ST_RDONLY)
    need(set(os.listdir(ROOT)) == {"closed.json", "fullchain.pem", "privkey.pem"})
    raw = secure_file("closed.json", 0, 0o444, 4096).read_bytes()
    doc = json.loads(raw)
    need(type(doc) is dict and raw == json.dumps(
        doc, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii"))
    need(set(doc) == {"purpose", "host", "env", "issued", "expires", *PROOFS})
    need(doc["purpose"] == "nico.closed-tls.v1" and doc["host"] == HOST
         and doc["env"] == dict(os.environ))
    for k in PROOFS:
        pin(doc[k])
    need(len({doc[k] for k in PROOFS}) == len(PROOFS))
    for key in DYNAMIC[:2]:
        need(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", os.environ[key])
             and int(os.environ[key].replace("-", ""), 16) != 0)
    need(os.environ["RAILWAY_DEPLOYMENT_ID"] != "2046fb98-6e89-4401-b48f-2058e70ba0df")
    pin(os.environ["RAILWAY_GIT_COMMIT_SHA"], 40)
    need(re.fullmatch(r"[a-z0-9-]+\.proxy\.rlwy\.net", os.environ["RAILWAY_TCP_PROXY_DOMAIN"]))
    for key in DYNAMIC[-2:]:
        port = os.environ[key]
        need(re.fullmatch("[1-9][0-9]{3,4}", port) and 1024 <= int(port) <= 65535)
    need(int(os.environ["RAILWAY_TCP_APPLICATION_PORT"]) != 8080)
    start, end = doc["issued"], doc["expires"]
    need(type(start) is type(end) is int and start <= time.time() < end <= start + 120)
    return doc, hashlib.sha256(raw).hexdigest()


def context(doc):
    chain = secure_file("fullchain.pem", 0, 0o444, 65536)
    key = secure_file("privkey.pem", 10001, 0o400, 16384)
    pem = chain.read_bytes()
    need(hashlib.sha256(pem).hexdigest() == doc["chain_sha256"])
    marker = b"-----END CERTIFICATE-----"
    need(pem.startswith(b"-----BEGIN CERTIFICATE-----") and marker in pem)
    der = ssl.PEM_cert_to_DER_cert((pem.split(marker, 1)[0] + marker).decode("ascii"))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    ctx.num_tickets = 0
    ctx.options |= ssl.OP_NO_TICKET
    ctx.load_cert_chain(chain, key, password=lambda: b"")
    need(ctx.keylog_filename is None)
    seen = []

    def sni(_, name, __):
        if name != HOST or seen:
            return ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME
        seen.append(True)
        return None

    ctx.sni_callback = sni
    return ctx, seen, hashlib.sha256(der).hexdigest()


def exchange(sock, ctx, remaining):
    # Feed one TLS record per handshake step. Never SSL_read, peek
    # for trailing application data, send application bytes or wait for HTTP.
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    channel = ctx.wrap_bio(incoming, outgoing, server_side=True)
    sent, received = hashlib.sha256(), hashlib.sha256()

    def take(n):
        data = bytearray()
        while len(data) < n:
            sock.settimeout(remaining())
            part = sock.recv(n - len(data))
            need(part)
            data.extend(part)
        return bytes(data)

    for index in range(16):
        header = take(5)
        need(header[0] in ((22,) if index == 0 else (20, 22, 23))
             and header[1:3] in (b"\x03\x01", b"\x03\x03"))
        size = int.from_bytes(header[3:], "big")
        need(0 < size <= 16640)
        record = header + take(size)
        received.update(record)
        incoming.write(record)
        try:
            channel.do_handshake()
        except ssl.SSLWantReadError:
            flight = outgoing.read()
            if flight:
                sent.update(flight)
                sock.settimeout(remaining())
                sock.sendall(flight)
            continue
        need(channel.version() == "TLSv1.3" and not channel.session_reused
             and not outgoing.pending and not incoming.pending and not channel.pending())
        return received.hexdigest(), sent.hexdigest()
    raise ValueError()


def qualify():
    # No exception text or untrusted protocol output, including TLS callbacks.
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGALRM, lambda *_: os._exit(1))
    signal.signal(signal.SIGTERM, lambda *_: os._exit(1))
    signal.setitimer(signal.ITIMER_REAL, 120)
    doc, scope = policy()
    start, end = doc["issued"], doc["expires"]
    stop = time.monotonic() + min(120, end - time.time())

    def remaining():
        left = min(stop - time.monotonic(), end - time.time())
        need(time.time() >= start and left > 0)
        return left

    signal.setitimer(signal.ITIMER_REAL, remaining())
    ctx, seen, leaf = context(doc)
    # Local duplicate stop only. Independent one-attempt custody is external.
    os.close(os.open("/tmp/nico-closed-tls-" + scope,
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.settimeout(remaining())
        listener.bind(("0.0.0.0", int(os.environ["RAILWAY_TCP_APPLICATION_PORT"])))
        listener.listen(1)
        conn, _ = listener.accept()
    with conn:
        stop = min(stop, time.monotonic() + 10)
        signal.setitimer(signal.ITIMER_REAL, remaining())
        rx, tx = exchange(conn, ctx, remaining)
    need(seen == [True])
    remaining()
    receipt = dict(kind="nico.closed-tls.v1", scope=scope, leaf=leaf,
                   client_flight=rx, server_flight=tx, tls="1.3",
                   release=False, admission=False)
    line = (json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    need(os.write(1, line) == len(line))
