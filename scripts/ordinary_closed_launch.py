"""Linux NICO launch prerequisite. No service or credential until independent exact boot admission."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import select
import signal
import socket
import stat
import struct
import sys
import time

HERE = "/usr/local/libexec/nico-closed"
PYTHON = "/usr/local/bin/python3"
CORE, TLS, WATCH = 10001, 10002, 10003
LIMIT = 300
FIXED = {
    "RAILWAY_PROJECT_ID": "4b5ff41e-ec40-486c-8461-83475ffa90a9",
    "RAILWAY_ENVIRONMENT_ID": "760805be-2eb2-4ef4-a476-5e10def95786",
    "RAILWAY_SERVICE_ID": "d9d51992-d34a-4348-a83d-1f760faaa6a8",
    "NICO_ORDINARY_LAUNCH": "closed-v1",
}
# Image defaults and public provider metadata only. Independently reject secrets
# at the service before launch. Stripping process env cannot undo their exposure.
ALLOWED = frozenset("""
HOME PATH HOSTNAME LANG LC_CTYPE PORT PWD SHLVL _ TERM GPG_KEY PYTHON_VERSION
PYTHON_SHA256 PYTHONUNBUFFERED PYTHONDONTWRITEBYTECODE PIP_NO_CACHE_DIR NODE_PATH
RAILWAY_PROJECT_NAME RAILWAY_ENVIRONMENT_NAME RAILWAY_SERVICE_NAME
RAILWAY_DEPLOYMENT_ID RAILWAY_SNAPSHOT_ID RAILWAY_REPLICA_ID RAILWAY_REPLICA_REGION
RAILWAY_GIT_COMMIT_SHA RAILWAY_GIT_BRANCH RAILWAY_GIT_AUTHOR RAILWAY_GIT_COMMIT_MESSAGE
RAILWAY_GIT_REPO_NAME RAILWAY_GIT_REPO_OWNER RAILWAY_PRIVATE_DOMAIN RAILWAY_RUN_UID
RAILWAY_DEPLOYMENT_DRAINING_SECONDS RAILWAY_DEPLOYMENT_OVERLAP_SECONDS
RAILWAY_HEALTHCHECK_TIMEOUT_SEC RAILWAY_DOCKERFILE_PATH RAILWAY_SHM_SIZE_BYTES
NICO_ENABLE_HOSTED_SCANNER_AUTORUN NICO_ALLOW_PROJECT_COMMANDS
NICO_ENABLE_FULL_HISTORY_SECRET_SCAN NICO_NODE_OPTIONS NICO_MAX_SCANNER_PARSE_BYTES
NICO_SCANNER_RAW_ARTIFACT_ROOT NICO_SCANNER_INSTALL_STRICT NICO_OSV_SCANNER_VERSION
NICO_GITLEAKS_VERSION NICO_TRUFFLEHOG_VERSION NICO_SEMGREP_VERSION NICO_ESLINT_VERSION
NICO_ESLINT_JS_VERSION NICO_TYPESCRIPT_ESLINT_VERSION NICO_TYPESCRIPT_VERSION
NICO_REQUIRE_DURABLE_DELIVERY_STORAGE NICO_REQUIRE_DURABLE_ASSESSMENT_STORAGE
NICO_ENABLE_SQLITE_DURABLE_STORAGE NICO_SQLITE_PATH NICO_TRUST_PROXY_HEADERS
NICO_TOOL_TIMEOUT_SECONDS NICO_TOTAL_SCAN_TIMEOUT_SECONDS NICO_OSV_TIMEOUT_SECONDS
NICO_HISTORY_TOOL_TIMEOUT_SECONDS NICO_WEB_WORKERS NICO_SEMGREP_HOME
NICO_ESLINT_MODULE_ROOT NICO_ESLINT_PARSER_ENTRY
""".split()) | FIXED.keys()
LIB = ctypes.CDLL(None, use_errno=True)
CRED = struct.Struct("3i")


def require(ok):
    if not ok:
        raise RuntimeError


def stop(*_):
    os._exit(78)


def prctl(op, arg=0):
    require(LIB.prctl(op, ctypes.c_ulong(arg), ctypes.c_ulong(0),
                      ctypes.c_ulong(0), ctypes.c_ulong(0)) == 0)


def restrict():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    prctl(4, 0)  # PR_SET_DUMPABLE
    os.umask(0o077)
    os.chdir("/")
    signal.pthread_sigmask(signal.SIG_SETMASK, [])
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGALRM):
        signal.signal(sig, stop)
    signal.alarm(LIMIT)


def drop(uid):
    prctl(38, 1)             # PR_SET_NO_NEW_PRIVS
    prctl(47, 4)             # PR_CAP_AMBIENT_CLEAR_ALL
    last = int(Path("/proc/sys/kernel/cap_last_cap").read_text())
    require(0 <= last < 256)
    for capability in range(last + 1):
        prctl(24, capability)  # PR_CAPBSET_DROP before losing CAP_SETPCAP
    os.setgroups([])
    os.setresgid(uid, uid, uid)
    os.setresuid(uid, uid, uid)
    # Clear inheritable as well as permitted/effective, including keepcaps hosts.
    header = (ctypes.c_uint32 * 2)(0x20080522, 0)
    empty = (ctypes.c_uint32 * 6)()
    require(LIB.capset(header, empty) == 0)
    prctl(4, 0)
    verify(uid)


def verify(uid):
    require(uid in (CORE, TLS, WATCH) and os.getresuid() == (uid,) * 3
            and os.getresgid() == (uid,) * 3 and os.getgroups() == [])
    rows = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    require(all(rows[k].split() == [str(uid)] * 4 for k in ("Uid", "Gid")))
    require(rows["NoNewPrivs"].strip() == "1" and not rows["Groups"].strip())
    require(all(int(rows["Cap" + k], 16) == 0 for k in ("Inh", "Prm", "Eff", "Bnd", "Amb")))


# Future protected enrollment must pin the new project, environment and app.
# A sealed G boot can only verify closure. It has no serving transition.
_G_IDS = None


def scope():
    require(os.getresuid() == (0, 0, 0) and set(os.environ) <= ALLOWED)
    require(os.path.realpath(sys.executable) == os.path.realpath(PYTHON))
    fixed = FIXED
    if os.getenv("NICO_ORDINARY_LAUNCH") == "sealed-g-v1":
        require(type(_G_IDS) is tuple and len(_G_IDS) == len(set(_G_IDS)) == 3)
        require(all(re.fullmatch(r"[0-9a-f-]{36}", v) and v not in FIXED.values() for v in _G_IDS))
        fixed = dict(zip(("RAILWAY_PROJECT_ID", "RAILWAY_ENVIRONMENT_ID",
                          "RAILWAY_SERVICE_ID"), _G_IDS, strict=True))
        fixed["NICO_ORDINARY_LAUNCH"] = "sealed-g-v1"
    require(all(os.getenv(k) == v for k, v in fixed.items()))
    require(os.getenv("RAILWAY_RUN_UID", "0") == "0")
    require(os.getenv("NICO_ALLOW_PROJECT_COMMANDS") == "false")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount = line.split()[4]
        require(not any(mount == d or mount.startswith(d + "/")
                        for d in ("/app", "/opt", "/usr", "/data")))
    meta = {}
    for k in ("DEPLOYMENT_ID", "SNAPSHOT_ID", "REPLICA_ID"):
        value = os.environ["RAILWAY_" + k]
        require(re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", value)
                and value.replace("-", "") != "0" * 32)
        meta[k] = value
    require(len(set(meta.values())) == 3 and
            meta["DEPLOYMENT_ID"] != "2046fb98-6e89-4401-b48f-2058e70ba0df")
    for location in (HERE, HERE + ".sha", os.path.realpath(PYTHON), "/app",
                     "/opt/nico-tools", "/opt/nico-qualified-pillow", "/opt/nico-owned-typecheck"):
        path = Path(location)
        for part in [path, *path.parents]:
            info = part.lstat()
            require(info.st_uid == 0 and not info.st_mode & 0o022 and
                    (stat.S_ISDIR(info.st_mode) or (part == path and stat.S_ISREG(info.st_mode))))
    commit = Path(HERE + ".sha").read_text()
    require(re.fullmatch("[0-9a-f]{40}", commit) and commit != "0" * 40
            and commit == os.environ["RAILWAY_GIT_COMMIT_SHA"])
    meta.update(fixed, commit=commit, challenge=os.urandom(32).hex(),
                launcher=hashlib.sha256(Path(HERE).read_bytes()).hexdigest())
    return meta


def seconds(end):
    left = end - time.clock_gettime(time.CLOCK_BOOTTIME)
    require(left > 0)
    return min(left, 1.0)


def private_directory():
    directory = Path("/run/nico-ordinary")
    for parent in (Path("/"), directory.parent):
        st = parent.lstat()
        require(st.st_uid == 0 and stat.S_ISDIR(st.st_mode) and not st.st_mode & 0o022)
    directory.mkdir(mode=0o711, exist_ok=False)
    os.chown(directory, 0, 0)
    directory.chmod(0o711)
    return directory


def bind_private():
    address = private_directory() / "exchange"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(address))
    os.chown(address, 0, TLS)
    os.chmod(address, 0o660)
    return sock


def admitted(frame, end, links):
    # Root installs the independent signed scope last. Neither the process nor
    # an environment switch can enroll its own trust anchor. No retry on error.
    while not Path("/run/nico-ordinary/scope.sig").exists():
        require(not select.select(links, [], links, seconds(end))[0])
    seconds(end)
    sys.path.extend(("/app", "/usr/local/lib/python3.11/site-packages"))
    # Skip nico/__init__.py (installs API patches). Only the admitted core
    # subsequently imports the real application package with its own config.
    import types
    package = types.ModuleType("_closed")
    package.__path__ = ["/app/nico/self_serve_candidate"]
    sys.modules["_closed"] = package
    from _closed import requester_split as split
    doc, pin = split.signed(frame)
    until = time.clock_gettime(time.CLOCK_BOOTTIME) + doc["expires"] - time.time()
    require(until > time.clock_gettime(time.CLOCK_BOOTTIME))
    return split, pin, until


def child(uid, parent, fd, end, server_fd):
    # Re-exec after dropping privileges, with an empty environment and only a
    # private bootstrap pipe-equivalent. Re-arm parent death after UID change.
    verify(uid)
    require(uid in (CORE, TLS) and os.getppid() == parent and
            set(os.environ) <= {"LC_CTYPE"} and fd > 2)
    os.environ.clear()
    prctl(1, signal.SIGKILL)
    require(os.getppid() == parent)
    with socket.socket(fileno=fd) as bootstrap:
        # A pre-fork pair would report the launcher as SO_PEERCRED. Create a
        # new pair here and transfer exactly one endpoint after final drop.
        mine, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with remote:
            require(socket.send_fds(bootstrap, [b"C"], [remote.fileno()]) == 1)
    with mine:
        mine.settimeout(seconds(end) + 10)
        frame = mine.recv(4097)
        require(0 < len(frame) <= 4096 and frame.startswith(b"NICO_CLOSED_V1 "))
        meta = json.loads(frame.split(b" ", 1)[1])
        require(meta["watch"] == parent and meta["core" if uid == CORE else "requester"] == os.getpid())
        require((server_fd > 2 if uid == CORE else server_fd == -1))
        if uid == CORE:
            os.set_inheritable(server_fd, False)
        split, pin, until = admitted(frame, end, [mine])
        mine.settimeout(max(0.1, end - time.clock_gettime(time.CLOCK_BOOTTIME)))
        signal.alarm(0)
        split.serve(uid, server_fd, mine, frame, until, pin)


def fork_role(uid, end, preceding, server):
    recv, send = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    parent = os.getpid()
    pid = os.fork()
    if pid:
        send.close()
        return pid, recv
    try:
        recv.close()
        for _, fd in preceding:
            fd.close()
        null = os.open("/dev/null", os.O_RDWR)
        for n in (0, 1, 2):
            os.dup2(null, n)
        os.close(null)
        private_fd = -1
        if uid == CORE:
            server.set_inheritable(True)
            private_fd = server.fileno()
        else:
            server.close()
        drop(uid)
        prctl(1, signal.SIGKILL)
        require(os.getppid() == parent)
        send.set_inheritable(True)
        os.execve(PYTHON, [PYTHON, "-I", "-S", "-B", HERE, str(uid),
                          str(parent), str(send.fileno()), repr(end), str(private_fd)], {})
    finally:
        stop()


def sealed_only(row, end):
    # Only the post-drop watch process reads the signed, content-free bundle.
    verify(WATCH)
    path = Path("/run/nico-ordinary/g-seal.json")
    while not path.exists():
        select.select([], [], [], seconds(end))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0
                and st.st_gid == WATCH and stat.S_IMODE(st.st_mode) == 0o440
                and 0 < st.st_size <= 65536)
        raw = stream.read(65537)
        require(len(raw) == st.st_size)
    sys.path.extend(("/app/scripts", "/usr/local/lib/python3.11/site-packages"))
    from ordinary_g.bootstrap import startup_interlock
    bundle = json.loads(raw)
    require(raw == json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode())
    require(type(bundle) is list and len(bundle) == 5)
    pairs = [(bytes.fromhex(msg), bytes.fromhex(sig)) for msg, sig in bundle]
    result = startup_interlock(*pairs[:4], frame=row, attestation=pairs[4])
    seconds(end)
    require(json.loads(result)["admission"] is False)
    os.write(1, b"NICO_G_SEALED admission=false release=false\n")
    stop()


def supervisor():
    meta = scope()
    os.environ.clear()
    signal.signal(signal.SIGCHLD, stop)
    for name in os.listdir("/proc/self/fd"):
        if int(name) > 2:
            try:
                os.close(int(name))
            except OSError as error:
                require(error.errno == 9)  # listdir's own closed directory fd
    # No inherited management descriptors. Container log transports may be
    # sockets. Keep only stdout for the fixed frame, never give it to children.
    require(all(os.fstat(n) for n in (0, 1, 2)))
    null = os.open("/dev/null", os.O_RDWR)
    os.dup2(null, 0)
    os.dup2(null, 2)
    os.close(null)
    end = time.clock_gettime(time.CLOCK_BOOTTIME) + LIMIT
    if meta["NICO_ORDINARY_LAUNCH"] == "sealed-g-v1":
        # Validate the parent path and create the protected directory using
        # the same custody rules. No fork, application, DB connection or listener.
        private_directory()
        drop(WATCH)
        meta.update(watch=os.getpid(), deadline_boottime=end, admitted=False, ready=False)
        row = b"NICO_CLOSED_V1 " + json.dumps(meta, sort_keys=True, separators=(",", ":")).encode() + b"\n"
        require(os.write(1, row) == len(row))
        sealed_only(row, end)
        stop()
    server = bind_private()
    st = os.lstat(server.getsockname())
    meta["socket"] = [st.st_dev, st.st_ino]
    children = []
    for role in (CORE, TLS):
        children.append(fork_role(role, end, children, server))
    server.close()
    drop(WATCH)
    links = []
    for uid, (pid, bootstrap) in zip((CORE, TLS), children, strict=True):
        with bootstrap:
            bootstrap.settimeout(10)
            data, anc, flags, _ = bootstrap.recvmsg(1, socket.CMSG_SPACE(4), socket.MSG_CMSG_CLOEXEC)
            require(data == b"C" and len(anc) == 1 and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC))
            level, kind, raw = anc[0]
            require(level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS and len(raw) == 4)
            link = socket.socket(fileno=struct.unpack("i", raw)[0])
            require(link.family == socket.AF_UNIX and link.type == socket.SOCK_SEQPACKET)
            require(CRED.unpack(link.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                               CRED.size)) == (pid, uid, uid))
            links.append(link)
    seconds(end)
    require(not select.select(links, [], links, 0)[0])
    meta.update(watch=os.getpid(), core=children[0][0], requester=children[1][0],
                deadline_boottime=end, admitted=False, ready=False)
    row = b"NICO_CLOSED_V1 " + json.dumps(meta, sort_keys=True, separators=(",", ":")).encode() + b"\n"
    require(os.write(1, row) == len(row))
    for link in links:
        link.sendall(row)
    split, pin, until = admitted(row, end, [])
    for link in links:
        link.settimeout(max(0.1, end - time.clock_gettime(time.CLOCK_BOOTTIME)))
        require(link.recv(65) == pin.encode("ascii"))
    seconds(end)
    require(split.signed(row)[1] == pin)
    links[0].sendall(pin.encode("ascii"))
    require(links[0].recv(65) == b"core-ready")
    seconds(end)
    require(split.signed(row)[1] == pin)
    links[1].sendall(pin.encode("ascii"))
    signal.alarm(0)
    while True:
        require(not select.select(links, [], links, seconds(until))[0])
        require(split.signed(row)[1] == pin)


if __name__ == "__main__":
    try:
        require(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
                and sys.argv[0] == HERE)
        restrict()
        if len(sys.argv) == 1:
            supervisor()
        elif len(sys.argv) == 6:
            child(*map(int, sys.argv[1:4]), float(sys.argv[4]), int(sys.argv[5]))
    except BaseException:
        pass
    stop()
