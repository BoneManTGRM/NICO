"""Private launcher draft. No CLI; external exact authorization is required."""
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
from time import monotonic

from runtime_receipt import RICH_HOLDS

DOCKER = "/usr/bin/docker"
IMAGE_PIN = "ubuntu@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
CONTAINER = re.compile(r"[0-9a-f]{64}", re.ASCII)
ENV = {
    "HOME": "/tmp", "TMPDIR": "/tmp", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
    "PATH": "/runtime/python/bin:/usr/bin:/bin", "TZ": "UTC",
    "PYTHONHASHSEED": "0", "LD_LIBRARY_PATH": "/runtime/python/lib",
}
ENTRY = "/runtime/python/bin/python3.11"
FLAGS = ["-P", "-s", "-S", "-B", "/driver/render_child.py"]
SCRATCH = "rw,noexec,nosuid,nodev,size=32m,mode=1777"
MEMORY = 384 * 1024 * 1024
FIXTURE_TIMEOUT = 75
TOTAL_TIMEOUT = 360
MAX_RECEIPT = 12 * 1024 * 1024
CLI_ENV = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LANG": "C.UTF-8"}


_CHILD_HOLDS = {
    **RICH_HOLDS,
    70: "child-isolation",
    71: "child-native-before",
    72: "child-render",
    73: "child-native-after",
    74: "child-receipt",
    75: "render-pdf-library-import",
    76: "render-rich-fixture-import",
    77: "render-phase9-fixture-import",
    78: "render-small-fixture-import",
    79: "render-canonical-import",
    80: "render-locale-setup",
    81: "render-english-build",
    82: "render-english-decode",
    83: "render-english-parse",
    84: "render-english-extract",
    85: "render-spanish-build",
    86: "render-spanish-decode",
    87: "render-spanish-parse",
    88: "render-spanish-extract",
    89: "render-repeat-build",
    90: "render-repeat-decode",
    91: "render-repeat-parse",
    92: "render-repeat-extract",
    93: "render-repeatability",
    94: "render-structure-reducer",
    95: "render-fixture-namespace",
    96: "render-fixture-origin",
    97: "render-fixture-missing-module",
    98: "sqlite-native-binding",
    99: "receipt-binding",
    100: "scanner-fixture-binding",
    101: "canonical-state-unclassified",
    102: "manifest-binding-unclassified",
}
LAUNCH_HOLDS = frozenset({
    "launch-admission", "staged-input-recheck", "launch-image-recheck",
    "container-create", "container-readback", "container-run",
    "container-cleanup", *_CHILD_HOLDS.values(),
})


class GuardedHold(Exception):
    def __init__(self, stage):
        self.stage = stage if stage in LAUNCH_HOLDS else "launch-admission"


def _cli(args, byte_limit, timeout, allowed_exit=(0,)):
    # Do not stream, log or preserve stdout/stderr. The scheduler bounds the
    # parent lifetime as well; all container names are allocated before create.
    with subprocess.Popen(
        [DOCKER, "--host", "unix:///var/run/docker.sock", *args],
        env=CLI_ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, start_new_session=True,
    ) as proc, selectors.DefaultSelector() as selector:
        deadline = monotonic() + timeout
        collected = bytearray()
        selector.register(proc.stdout, selectors.EVENT_READ)
        try:
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("launcher-deadline")
                data = os.read(proc.stdout.fileno(), min(65536, byte_limit - len(collected) + 1))
                if not data:
                    break
                collected.extend(data)
                if len(collected) > byte_limit:
                    raise ValueError("launcher-output-budget")
            rc = proc.wait(timeout=max(0.001, deadline - monotonic()))
            if rc not in allowed_exit:
                raise ValueError("launcher-command-failed")
            return bytes(collected), rc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def _inspect(args, budget):
    raw, _ = _cli(args, 256 * 1024, budget)
    rows = json.loads(raw)
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise ValueError("launcher-inspect-cardinality")
    return rows[0]


def _image(budget):
    row = _inspect(["image", "inspect", IMAGE_PIN], budget)
    image_id = row.get("Id", "")
    if (not DIGEST.fullmatch(image_id) or row.get("Os") != "linux"
            or row.get("Architecture") != "amd64" or IMAGE_PIN not in row.get("RepoDigests", [])
            or row.get("Config", {}).get("Volumes")):
        raise ValueError("launcher-image-identity")
    return image_id


def _readback(row, mounts, mode, image):
    h, c = row["HostConfig"], row["Config"]
    hard = {
        "NetworkMode": "none", "Privileged": False, "ReadonlyRootfs": True,
        "Memory": MEMORY, "MemorySwap": MEMORY, "NanoCpus": 1_000_000_000,
        "PidsLimit": 32,
    }
    if (row.get("Image") != image or row.get("State", {}).get("Status") != "created"
            or any(h.get(k) != v for k, v in hard.items())
            or h.get("CapDrop") != ["ALL"] or h.get("CapAdd")
            or h.get("SecurityOpt") != ["no-new-privileges"]
            or h.get("LogConfig", {}).get("Type") != "none"
            or h.get("Tmpfs") != {"/tmp": SCRATCH}
            or any(h.get(k) for k in ("Devices", "DeviceRequests", "Links", "PortBindings", "VolumesFrom"))
            or c.get("User") != "65532:65532" or c.get("Entrypoint") != [ENTRY]
            or c.get("Cmd") != [*FLAGS, mode] or c.get("WorkingDir") != "/tmp"
            or c.get("Tty") is not False or c.get("OpenStdin") is not False
            or sorted(c.get("Env", [])) != sorted(f"{k}={v}" for k, v in ENV.items())):
        raise ValueError("launcher-setup-drift")
    actual = {}
    for item in row.get("Mounts", []):
        dest = item["Destination"]
        if (dest in actual or item.get("Type") != "bind" or item.get("RW") is not False
                or item.get("Propagation") != "rprivate"):
            raise ValueError("launcher-mount-drift")
        actual[dest] = item["Source"]
    if actual != mounts:
        raise ValueError("launcher-mount-set")


def _mount_paths(staged):
    if set(staged) != {"/fixture", "/runtime/python", "/runtime/deps", "/driver"}:
        raise ValueError("launcher-staged-set")
    mounts = {}
    for dest, source in staged.items():
        path = Path(source)
        if (not path.is_absolute() or path.resolve(strict=True) != path
                or not path.is_dir() or any(c in str(path) for c in ',\n\r')):
            raise ValueError("launcher-staged-path")
        mounts[dest] = str(path)
    if len(set(mounts.values())) != 4:
        raise ValueError("launcher-duplicate-source")
    return mounts


def prepare_launcher(lease, staged_mounts, verify_staged):
    """The caller supplies a separately reviewed live lease and input verifier.

    verify_staged must independently bind the exact source/driver/runtime/font
    and ELF manifests to sealed roots and verify there are no nested mounts;
    observation is not provenance. Never bind to a permissive shim.
    """
    order = [(r, m) for m in ("baseline", "structural")
             for r in ("production", "staging", "diagnostic", "historical_copy", "production_bound")]
    deadline = monotonic() + TOTAL_TIMEOUT
    remaining = iter(order)

    def checked_launch(role, mode, state):
        if next(remaining, None) != (role, mode):
            raise ValueError("launcher-order")
        # Both arms reuse the same authenticated diagnostic mounts and lease.
        command_mode = mode
        if role in ("diagnostic", "historical_copy"):
            command_mode += ":bound" if role == "diagnostic" else ":historical"
            role = "diagnostic"
        elif role == "production_bound":
            command_mode += ":production-bound"
            role = "production"
        lease.require_current(role, mode)
        mounts = _mount_paths(staged_mounts(role))
        fixture_deadline = min(deadline, monotonic() + FIXTURE_TIMEOUT)

        def budget(max_secs):
            window = fixture_deadline - monotonic()
            if window <= 0:
                raise TimeoutError("launcher-budget")
            return min(max_secs, window)

        # Returns only on complete exact, fresh provenance. Passing paths from
        # a candidate process or allowing a mutable root is not admissible.
        state[0] = "staged-input-recheck"
        verify_staged(role, mode, mounts)
        state[0] = "launch-image-recheck"
        image = _image(budget(12))
        name = "nico-v87-" + os.urandom(16).hex()
        args = [
            "create", "--name", name, "--pull", "never", "--network", "none",
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--log-driver", "none", "--user", "65532:65532", "--workdir", "/tmp",
            "--pids-limit", "32", "--memory", str(MEMORY), "--memory-swap", str(MEMORY),
            "--cpus", "1", "--tmpfs", "/tmp:" + SCRATCH, "--entrypoint", ENTRY,
        ]
        for k, v in ENV.items():
            args.extend(("--env", f"{k}={v}"))
        for dest, src in mounts.items():
            args.extend(("--mount", f"type=bind,src={src},dst={dest},readonly,bind-propagation=rprivate"))
        failed_stage = None
        try:
            state[0] = "container-create"
            raw, _ = _cli([*args, image, *FLAGS, command_mode], 256, budget(12))
            cid = raw.decode("ascii").strip()
            if not CONTAINER.fullmatch(cid):
                raise ValueError("launcher-container-id")
            state[0] = "container-readback"
            record = _inspect(["container", "inspect", cid], budget(12))
            if record.get("Id") != cid or record.get("Name") != "/" + name:
                raise ValueError("launcher-container-name")
            _readback(record, mounts, command_mode, image)
            lease.require_current(role, mode)
            state[0] = "container-run"
            receipt, rc = _cli(["start", "--attach", cid], MAX_RECEIPT,
                               budget(FIXTURE_TIMEOUT), allowed_exit=(0, *_CHILD_HOLDS))
            if rc != 0:
                state[0] = _CHILD_HOLDS[rc]
                raise GuardedHold(state[0])
            return receipt
        except Exception:
            failed_stage = state[0]
            raise
        finally:
            state[0] = "container-cleanup"
            # The unique allocated name allows cleanup even after a create
            # timeout. An absent container is not presumed after a CLI error.
            _cli(["rm", "--force", name], 256, 12, allowed_exit=(0, 1))
            out, _ = _cli(["container", "ls", "--all", "--quiet",
                           "--filter", f"name=^/{name}$"], 256, 12)
            if out.strip():
                raise ValueError("launcher-cleanup-unconfirmed")
            if failed_stage is not None:
                state[0] = failed_stage

    def launch(role, mode):
        state = ["launch-admission"]
        try:
            return checked_launch(role, mode, state)
        except Exception:
            # The stage comes only from reviewed constants, never child text.
            raise GuardedHold(state[0]) from None

    return launch
