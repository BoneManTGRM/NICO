"""One owner-enrolled boot, two applications. No key material in the control protocol."""
from dataclasses import dataclass
import logging
import os
import re
import socket
import stat
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import requester_origin as origin
from .requester_wire import ROOT, CORE, TLS, Client, custody, digest, encode, decode, need

WATCH = 10003
CORE_FD = None
ACTIVE = None
DOMAIN = b"nico.ordinary.split.v1\x00"


def read_root(name, maximum, gid=0, mode=0o444):
    path = ROOT / name
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        need(st.st_uid == 0 and st.st_gid == gid and stat.S_ISREG(st.st_mode)
             and stat.S_IMODE(st.st_mode) == mode and st.st_nlink == 1)
        raw = f.read(maximum+1)
        need(0 < len(raw) <= maximum)
        return raw


def signed(frame):
    raw = read_root("scope.json", 4096)
    sig = read_root("scope.sig", 64)
    key = origin._VERIFIER_KEY
    need(type(key) is bytes and len(key) == 32 and len(sig) == 64)
    Ed25519PublicKey.from_public_bytes(key).verify(sig, DOMAIN + raw)
    doc = decode(raw)
    need(raw == encode(doc) and set(doc) == {"owner","frame","generation","origin","issued","issuer","edition",
                                            "expires","http_port","core_config","tls_config"})
    need(doc["frame"] == digest(frame) and type(doc["owner"]) is int and doc["owner"] == 235159333
         and re.fullmatch("[0-9a-f]{40}", doc["edition"]) and doc["edition"] != "0"*40)
    need(all(origin._pin(doc[k]) for k in ("generation","origin","issuer","core_config","tls_config")))
    need(type(doc["issued"]) is type(doc["expires"]) is int and
         doc["issued"] <= time.time() < doc["expires"] <= doc["issued"] + 3600)
    need(type(doc["http_port"]) is int and doc["http_port"] == 8080)
    need(decode(frame.split(b" ",1)[1])["socket"] == custody())
    return doc, digest(raw)


@dataclass(frozen=True)
class Epoch:
    frame: bytes
    pin: str
    core: int
    requester: int
    generation: str
    admission: origin.Admission
    deadline: float

    def current(self, role):
        need(role in (CORE,TLS) and os.getpid() == (self.core if role == CORE else self.requester)
             and os.getresuid() == (role,)*3 and os.getresgid() == (role,)*3 and not os.getgroups())
        need(time.clock_gettime(time.CLOCK_BOOTTIME) < self.deadline)
        doc, pin = signed(self.frame)
        need(pin == self.pin and self.admission.current())
        if role == CORE:
            need(digest(read_root("issuer.json", 4096, CORE, 0o440)) == doc["issuer"])


PUBLIC = frozenset("""
NICO_REQUESTER_SAME_ORIGIN NICO_REQUESTER_ENTRY_ENABLED NICO_REQUESTER_PREFILL_ENABLED
NICO_REQUESTER_PREFILL_RETENTION_VERIFIED NICO_REQUESTER_DIRECT_RETURN_ENABLED
NICO_REQUESTER_HANDOFF_ENABLED NICO_REQUESTER_ORIGIN NICO_REQUESTER_BACKEND_ORIGIN
NICO_REQUESTER_GITHUB_CALLBACK NICO_REQUESTER_GITHUB_CLIENT_ID NICO_REQUESTER_GITHUB_APP_ID
NICO_REQUESTER_TERMS_REVISION
""".split())


def configure(role, frame, doc, pin, deadline):
    label = "core" if role == CORE else "tls"
    raw = read_root(label + ".json", 65536, role, 0o440)
    need(digest(raw) == doc[label + "_config"])
    config = decode(raw)
    need(encode(config) == raw and PUBLIC <= config.keys()
         and config["NICO_REQUESTER_GITHUB_APP_ID"] == "5973951")
    need(all(isinstance(v,str) and "\0" not in v for v in config.values()))
    meta = decode(frame.split(b" ",1)[1])
    if role == TLS:
        # No DB/OAuth secret, administrator, app signing or provider credentials.
        need(set(config) == PUBLIC and not os.access(ROOT / "issuer.json", os.R_OK))
    else:
        need(all(k == "DATABASE_URL" or re.fullmatch("NICO_[A-Z0-9_]+", k) for k in config))
        need(config["NICO_ALLOW_PROJECT_COMMANDS"] == "false" and
             config["NICO_POSTGRES_SCHEMA_MODE"] == "preprovisioned"
             and config["NICO_ENABLE_SQLITE_DURABLE_STORAGE"] == "false"
             and config["NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED"] == "1"
             and config["NICO_DB_RUNTIME_ROLE"] == "nico_runtime_1953"
             and config["NICO_DB_SCHEMA"] == "nico_g_" + doc["generation"][:56]
             and config["DATABASE_URL"] and config["NICO_REQUESTER_GITHUB_CLIENT_SECRET"]
             and origin._pin(config["NICO_LIFECYCLE_SCOPE_SHA256"])
             and origin._pin(config["NICO_LIFECYCLE_DATABASE_SHA256"]))
        need("NICO_REQUESTER_SCOPED_POLICY_JSON" not in config
             and config["NICO_REQUESTER_STORAGE_MODE"] == "isolated-v1"
             and config["NICO_REQUESTER_PILOT_ONLY"] == "0"
             and config["NICO_REQUESTER_ISSUER_POLICY_FILE"] == str(ROOT / "issuer.json"))
        os.environ.update(PATH="/usr/local/bin:/usr/bin:/bin", NODE_PATH="/usr/local/lib/node_modules")
        os.chdir("/app")
    os.environ.update(config)
    for field in ("PROJECT_ID","ENVIRONMENT_ID","SERVICE_ID"):
        os.environ["RAILWAY_"+field] = meta["RAILWAY_"+field]
    for field in ("DEPLOYMENT_ID","REPLICA_ID","SNAPSHOT_ID"):
        os.environ["RAILWAY_"+field] = meta[field]
    os.environ.update(RAILWAY_GIT_COMMIT_SHA=meta["commit"], NICO_RELEASE_COMMIT_SHA=meta["commit"],
                      NICO_REQUESTER_BOOT_RECEIPT=doc["origin"], NICO_ORDINARY_IPC=label)
    admission = origin.authorized()
    need(admission and admission.receipt_hash == doc["origin"]
         and doc["expires"] <= admission.expires and admission.listener_port != doc["http_port"])
    epoch = Epoch(frame, pin, meta["core"], meta["requester"], doc["generation"], admission, deadline)
    epoch.current(role)
    return epoch


def bind_core(public):
    global CORE_FD
    from . import requester_core as ipc
    from .issuer_policy import current_native_policy
    policy = current_native_policy()
    need(policy is not None and policy.recipient_actor_id == 235159333
         and policy.app_id == 5973951 and policy.installation_id == 187067185)
    need(ACTIVE and CORE_FD is not None and ipc.rx.enabled()
         and ipc.rx.root._GENERATION_SHA256 == ACTIVE.generation
         and ipc.rx.root._AUTHORIZED_EDITION == signed(ACTIVE.frame)[0]["edition"])
    listener, CORE_FD = CORE_FD, None
    return ipc.install(public, ACTIVE, listener)


def application(role, epoch, fd):
    global ACTIVE, CORE_FD
    need(ACTIVE is None)
    ACTIVE = epoch
    if role == CORE:
        need(fd > 2 and not os.access(origin._DIRECTORY / "privkey.pem", os.R_OK))
        CORE_FD = socket.socket(fileno=fd)
        from nico.api.specialist_ship_ready_bootstrap import app
        need(CORE_FD is None)
        return app, {}
    from fastapi import FastAPI
    from .requester_gateway import dedicated_requester
    need(fd == -1 and not os.access(ROOT / "core.json", os.R_OK))
    port = epoch.admission.listener_port
    origin.listener_options(["uvicorn","nico.api.specialist_ship_ready_bootstrap:app",
                             "--host","0.0.0.0","--port",str(port),"--workers","1"])
    # Empty lifespan host. Only the dedicated gateway and fixed protocol run here.
    host = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    gateway = dedicated_requester(host, None, channel=Client(epoch))
    return gateway, dict(ssl_keyfile=str(origin._DIRECTORY / "privkey.pem"),
                         ssl_certfile=str(origin._DIRECTORY / "fullchain.pem"))


def serve(role, fd, link, frame, deadline, expected):
    doc, pin = signed(frame)
    need(pin == expected)
    need(role in (CORE, TLS))
    epoch = configure(role, frame, doc, pin, deadline)
    if role == CORE and __package__ == "_closed":
        # Re-enter with canonical module identities (including Admission).
        # The second read must match the same scope and role config hashes.
        from nico.self_serve_candidate import requester_split
        return requester_split.serve(role, fd, link, frame, deadline, expected)
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("uvicorn.asgi").disabled = True
    if role == TLS:
        logging.disable(logging.CRITICAL)
    import uvicorn
    app, tls = application(role, epoch, fd)
    port = doc["http_port"] if role == CORE else epoch.admission.listener_port
    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            need(self.started and not self.should_exit)
            epoch.current(role)
            if role == CORE:
                link.sendall(b"core-ready")

    server = Server(uvicorn.Config(app, host="0.0.0.0", port=port, workers=1,
        interface="asgi3", lifespan="on", log_config=None, access_log=False, proxy_headers=False,
        server_header=False, ws="none", **tls))
    # The supervisor only releases these two independently validated children.
    link.sendall(pin.encode("ascii"))
    need(link.recv(65) == pin.encode("ascii"))
    epoch.current(role)
    server.run()
    os._exit(78)
