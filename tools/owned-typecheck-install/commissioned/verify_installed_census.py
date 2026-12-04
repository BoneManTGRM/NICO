"""Compare an actual read-only NICO npm installation with the privately retained namespace."""
import hashlib
import json
import os
import resource
import socket
from pathlib import Path
import stat
import subprocess
import sys
import threading

EXPECTED = "a51aa0cf9114c72926593177498ccb89d0df52d4478b70fc29151927f8f59e3f"
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC


def require(ok):
    if not ok:
        raise ValueError("installed_census_unverified")


def open_absolute(path, flags):
    require(path.is_absolute() and ".." not in path.parts and len(path.parts) > 1)
    fd = os.open("/", DIR)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        return os.open(path.name, flags, dir_fd=fd)
    finally:
        os.close(fd)


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_mtime_ns, info.st_ctime_ns)


def verify(root):
    require(os.geteuid() != 0)
    files, dirs, links = {}, [], {}
    byte_total = count = 0
    directory = open_absolute(root, DIR)
    require(os.fstatvfs(directory).f_flag & os.ST_RDONLY)

    def walk(fd, prefix):
        nonlocal byte_total, count
        before = stamp(os.fstat(fd))
        for name in sorted(os.listdir(fd)):
            key = prefix + name
            require(key.isascii() and len(key) < 1024 and not any(ord(c) < 32 or c == "\\" for c in key))
            count += 1
            require(count <= 40000)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, DIR, dir_fd=fd)
                try:
                    require(stamp(info) == stamp(os.fstat(child)))
                    dirs.append(key)
                    walk(child, key + "/")
                finally:
                    os.close(child)
            elif stat.S_ISLNK(info.st_mode):
                target = os.readlink(name, dir_fd=fd)
                require(len(target) <= 4096)
                links[key] = target
            else:
                require(stat.S_ISREG(info.st_mode) and len(files) < 16000
                        and info.st_size <= 160 << 20 and info.st_nlink == 1)
                byte_total += info.st_size
                require(byte_total <= 450 << 20)
                with os.fdopen(os.open(name, FILE, dir_fd=fd), "rb") as inp:
                    require(stamp(info) == stamp(os.fstat(inp.fileno())))
                    digest = hashlib.sha256()
                    remaining = info.st_size
                    while remaining:
                        part = inp.read(min(262144, remaining))
                        require(part)
                        digest.update(part)
                        remaining -= len(part)
                    require(not inp.read(1) and stamp(info) == stamp(os.fstat(inp.fileno())))
                files[key] = [info.st_size, digest.hexdigest()]
        require(before == stamp(os.fstat(fd)))

    try:
        walk(directory, "")
    finally:
        os.close(directory)
    projection = {
        "schema": "nico.private-installed-namespace-projection.v1",
        "target_commit": "faaa10b037eb58e4175561b96dadf0d929764df4",
        "origin_index_sha256": "6e418df4f155bffc7ac04943fd62cc598ac3a8dda8bb868ade05cd7ff2caa4d4",
        "files": files, "directories": sorted(dirs), "symlinks": links,
    }
    raw = (json.dumps(projection, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    require(hashlib.sha256(raw).hexdigest() == EXPECTED)
    return raw


V8_HEAP_FAILURE_LINES = (
    b"FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory",
    b"FATAL ERROR: Ineffective mark-compacts near heap limit Allocation failed - JavaScript heap out of memory",
)
COMPARE_ABORT_MARKERS = (
    b"NICO_COMPARE_PHASE:entry",
    b"NICO_COMPARE_PHASE:imports",
    b"NICO_COMPARE_PHASE:census",
    b"NICO_COMPARE_PHASE:compiler",
    b"NICO_COMPARE_PHASE:full-host",
    b"NICO_COMPARE_PHASE:reduced-host",
    b"NICO_COMPARE_PHASE:resolver-parity",
)


def drain_abort_pipe(fd, observed):
    # Examine at most 64 KiB, but keep draining so the pipe does not block Node.
    # Neither the inspected bytes nor unmatched text are retained or emitted.
    tail = b""
    budget = 65_536
    with os.fdopen(fd, "rb", buffering=0) as source:
        while data := source.read(4096):
            fragment = data[:budget]
            budget -= len(fragment)
            if not fragment:
                continue
            *lines, tail = (tail + fragment).split(b"\n")
            for line in lines:
                if line in V8_HEAP_FAILURE_LINES:
                    observed[0] = 85
                elif observed[0] != 85 and line in COMPARE_ABORT_MARKERS:
                    marker = 86 + COMPARE_ABORT_MARKERS.index(line)
                    if marker == observed[0] + 1 or (observed[0] == 83 and marker == 86):
                        observed[0] = marker
            # Oversize partial lines cannot match a permitted token.
            if len(tail) > 256:
                tail = b"\x00"


def compare(revision, run):
    stage = Path("/home/runner/work/_temp/nico-typegen-stage")
    node = Path("/home/runner/work/_temp/nico-typegen-runtime/node")
    require(os.geteuid() != 0 and len(revision) == 40 and all(c in "0123456789abcdef" for c in revision)
            and run.isascii() and run.isdecimal() and not run.startswith("0") and len(run) <= 20)
    require({name for _, name in socket.if_nameindex()} == {"lo"})
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    require(status["NoNewPrivs"].strip() == "1" and int(status["CapEff"], 16) == 0)
    with os.fdopen(open_absolute(Path("/run/compare_prepared_resolver.cjs"), FILE), "rb") as driver:
        require(os.fstat(driver.fileno()).st_uid == 0 and os.fstatvfs(driver.fileno()).f_flag & os.ST_RDONLY)
    with os.fdopen(open_absolute(stage / "source-inventory.json", FILE), "rb") as src:
        require(os.fstatvfs(src.fileno()).f_flag & os.ST_RDONLY)
    projection = verify(stage / "web/node_modules")
    command = [str(node), "--permission", "--max-old-space-size=640", "--allow-fs-read=/run",
               f"--allow-fs-read={stage / 'source-inventory.json'}", f"--allow-fs-read={stage / 'web'}",
               "/run/compare_prepared_resolver.cjs", revision, run]
    # With SIGABRT expected, do not let the child retain a core image.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    read_fd, write_fd = os.pipe()
    observed = [83]
    reader = threading.Thread(target=drain_abort_pipe, args=(read_fd, observed), daemon=True)
    try:
        reader.start()
    except RuntimeError:
        os.close(read_fd)
        os.close(write_fd)
        return 78
    try:
        done = subprocess.run(command, input=projection, cwd="/", env={"LANG": "C.UTF-8"},
                              stdout=subprocess.DEVNULL, stderr=write_fd, timeout=240)
    except subprocess.TimeoutExpired:
        return 79
    except OSError:
        return 78
    finally:
        os.close(write_fd)
        reader.join(timeout=1)
    # Record only fixed process categories; never relay stderr or a raw status.
    if done.returncode < 0:
        if done.returncode == -6:  # SIGABRT
            return 83 if reader.is_alive() else observed[0]
        if done.returncode == -9:  # SIGKILL
            return 84
        return 80
    if done.returncode == 1:
        return 81
    return done.returncode if done.returncode in (0, 68, 70, 71, 72, 73, 74, 75, 76, 77, 93, 94, 95, 96, 97, 98, 99, 100, 101) else 82


if __name__ == "__main__":
    try:
        if len(sys.argv) == 4 and sys.argv[1] == "--compare-only":
            raise SystemExit(compare(sys.argv[2], sys.argv[3]))
        require(len(sys.argv) == 2)
        verify(Path(sys.argv[1]))
    except Exception:
        raise SystemExit("Installed dependency census unavailable") from None
