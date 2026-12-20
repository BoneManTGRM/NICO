"""Draft exact push event gate for NICO's fixture-free preflight. No execution."""
import json
import os
import re
from pathlib import Path
import subprocess

EXPECTED_REPO = "BoneManTGRM/NICO"
EXPECTED_REPO_ID = 1282576027
OWNER_ID = 235159333
EXPECTED_REF = "refs/heads/release/ordinary-production-promotion-v5-runtime-preflight"
EXPECTED_PARENT = "bb832500af802c18477fbc24eb6577930008a257"
HEX40 = re.compile(r"[0-9a-f]{40}", re.ASCII)

def approved_push_receipt(*, expected_tree, checkout):
    # expected_tree = independently authenticated, owner-approved tree.
    # An untrusted workflow output is never sufficient to supply this value.
    env = os.environ
    actor_id = env.get("GITHUB_ACTOR_ID")
    sha = env.get("GITHUB_SHA", "")
    if (env.get("GITHUB_REPOSITORY") != EXPECTED_REPO
            or env.get("GITHUB_REPOSITORY_ID") != str(EXPECTED_REPO_ID)
            or env.get("GITHUB_EVENT_NAME") != "push"
            or env.get("GITHUB_RUN_ATTEMPT") != "1"
            or env.get("GITHUB_REF") != EXPECTED_REF
            or actor_id != str(OWNER_ID)
            or env.get("GITHUB_TRIGGERING_ACTOR") != env.get("GITHUB_ACTOR")
            or not HEX40.fullmatch(sha)
            or not isinstance(expected_tree, str) or not HEX40.fullmatch(expected_tree)):
        raise ValueError("preflight-admission")
    with Path(env["GITHUB_EVENT_PATH"]).open("rb") as event_file:
        raw = event_file.read(256 * 1024 + 1)
    if not 0 < len(raw) <= 256 * 1024:
        raise ValueError("preflight-event-size")
    event = json.loads(raw)
    if (event.get("ref") != EXPECTED_REF or event.get("before") != "0"*40
            or event.get("after") != sha or event.get("created") is not True
            or event.get("deleted") is not False or event.get("forced") is not False
            or event.get("repository", {}).get("id") != EXPECTED_REPO_ID
            or event.get("repository", {}).get("full_name") != EXPECTED_REPO
            or event.get("sender", {}).get("id") != OWNER_ID
            or event.get("head_commit", {}).get("id") != sha):
        raise ValueError("preflight-event-identity")
    checkout = Path(checkout).resolve(strict=True)
    opts = dict(cwd=checkout, text=True, timeout=10, stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
                     "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1"})
    def git(*args):
        return subprocess.check_output(["/usr/bin/git", "--no-optional-locks",
                                        "-c", "core.fsmonitor=false",
                                        "-c", "core.hooksPath=/dev/null", *args], **opts).strip()
    if (git("rev-parse", "--show-toplevel") != str(checkout)
            or git("rev-list", "--parents", "-n", "1", "HEAD") != f"{sha} {EXPECTED_PARENT}"
            or git("rev-parse", "HEAD^{tree}") != expected_tree
            or git("status", "--porcelain=v1", "--untracked-files=all")
            or git("clean", "-ndx")):
        raise ValueError("preflight-checkout")
    return {"status": "source-admission-ok"}

"""Stage A only: existing runner Docker containment capability (no PDF imports)."""
import json
import re
import subprocess

DOCKER = "/usr/bin/docker"
REF = "ubuntu@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a"
INSIDE = """set -eu
set -- /sys/class/net/*
test "$#" -eq 1
test "$1" = /sys/class/net/lo
test "$(id -u)" = 65532
test "$(id -g)" = 65532
test ! -e /fixtures
test ! -e /var/run/docker.sock
"""
HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)

def _docker(*args, seconds=15, output=False):
    try:
        return subprocess.run([DOCKER, *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=seconds, check=False,
                              env={"PATH": "/usr/bin:/bin", "HOME": "/tmp"})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError("engine-command-held") from e

def _inspect(*args):
    result = _docker(*args, output=True)
    if result.returncode or not 0 < len(result.stdout) <= 32_768:
        raise ValueError("engine-readback-held")
    rows = json.loads(result.stdout)
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise ValueError("engine-readback-shape")
    return rows[0]

def probe(*, unique_name, run_id, sha):
    # Name must be fixed from the admitted numeric run/job identity.
    if not re.fullmatch(r"nico-pdf-empty-[0-9]+-0", unique_name):
        raise ValueError("route-name")
    # A cache miss is permitted exactly one public, digest-pinned pull under
    # the approved V5 one-run scope. The container itself never pulls or networks.
    local = _docker("image", "inspect", REF)
    if local.returncode != 0:
        pulled = _docker("pull", "--platform", "linux/amd64", REF, seconds=90)
        if pulled.returncode != 0:
            raise ValueError("approved-image-pull-held")
    image = _inspect("image", "inspect", REF)
    image_id = image.get("Id", "")
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id)
            or image.get("Architecture") != "amd64" or image.get("Os") != "linux"
            or REF not in (image.get("RepoDigests") or [])):
        raise ValueError("local-image-unverified")
    if _docker("container", "inspect", unique_name).returncode == 0:
        raise ValueError("name-in-use")
    pending = _docker(
        "create", "--name", unique_name, "--network", "none", "--pull", "never",
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--log-driver", "none", "--pids-limit", "32", "--memory", "96m", "--cpus", "1",
        "--label", "com.nico.ordinary.preflight-run=" + run_id,
        "--label", "com.nico.ordinary.preflight-sha=" + sha,
        "--user", "65532:65532", "--entrypoint", "/bin/sh", image_id, "-c", INSIDE,
        output=True,
    )
    if pending.returncode:
        # A failure or timeout is not a success or permission to retry.
        raise ValueError("capsule-create-held")
    identity = pending.stdout.decode("ascii").strip()
    if not HEX.fullmatch(identity):
        raise ValueError("capsule-identity-held")
    try:
        obj = _inspect("container", "inspect", identity)
        host = obj["HostConfig"]
        config = obj["Config"]
        if (obj.get("Image") != image_id or obj.get("Mounts")
                or host.get("NetworkMode") != "none" or host.get("Privileged") is not False
                or host.get("ReadonlyRootfs") is not True or host.get("CapAdd")
                or set(host.get("CapDrop") or []) != {"ALL"}
                or set(host.get("SecurityOpt") or []) != {"no-new-privileges"}
                or (host.get("LogConfig") or {}).get("Type") != "none"
                or host.get("PortBindings") or host.get("DeviceRequests")
                or config.get("User") != "65532:65532"
                or config.get("Entrypoint") != ["/bin/sh"]
                or config.get("Cmd") != ["-c", INSIDE]):
            raise ValueError("capsule-settings-held")
        if _docker("start", "--attach", identity, seconds=20).returncode:
            raise ValueError("capsule-empty-check-failed")
        final = _inspect("container", "inspect", identity)["State"]
        if final.get("Status") != "exited" or final.get("ExitCode") != 0:
            raise ValueError("capsule-exit-held")
    finally:
        dispose_exact_container(name=unique_name, immutable_image=image_id,
                                run_id=run_id, approved_sha=sha, returned_id=identity)
    return {"status": "empty-container-capability-ok"}

"""Ambiguous creation cleanup guard draft: no retry and no broad Docker cleanup."""
def reconcile_created_container(*, name, immutable_image, run_id, approved_sha, returned_id=None):
    # The name was verified absent immediately before a single create attempt.
    # The create command includes two exact labels supplied by protected admission:
    # com.nico.ordinary.preflight-run = numeric GitHub run id
    # com.nico.ordinary.preflight-sha = exact approved candidate SHA
    obj = _inspect("container", "inspect", name)
    labels = obj.get("Config", {}).get("Labels") or {}
    actual = obj.get("Id")
    if (obj.get("Name") != "/" + name or not isinstance(actual, str) or not HEX.fullmatch(actual)
            or returned_id is not None and actual != returned_id
            or obj.get("Image") != immutable_image
            or labels.get("com.nico.ordinary.preflight-run") != str(run_id)
            or labels.get("com.nico.ordinary.preflight-sha") != approved_sha):
        raise ValueError("capsule-identity-unverified")
    return actual

def dispose_exact_container(*, name, immutable_image, run_id, approved_sha, returned_id=None):
    identity = reconcile_created_container(name=name, immutable_image=immutable_image,
        run_id=run_id, approved_sha=approved_sha, returned_id=returned_id)
    result = _docker("rm", "-f", identity)
    if result.returncode:
        raise ValueError("capsule-cleanup-held")
    # A bare failing inspect is not absence: daemon access can fail too.
    remain = _docker("container", "ls", "-aq", "--no-trunc",
                     "--filter", "id=" + identity, output=True)
    if remain.returncode != 0 or remain.stdout.strip() != b"":
        raise ValueError("capsule-cleanup-unverified")

if __name__ == "__main__":
    try:
        checkout = Path(__file__).resolve().parents[1]
        observed_tree = os.environ.get("NICO_OBSERVED_QT_TREE")
        approved_push_receipt(expected_tree=observed_tree, checkout=checkout)
        # The owning caller separately pins commit/tree before publishing the ref.
        # An observation in this diagnostic is never a merge or release verdict.
        run_id = os.environ["GITHUB_RUN_ID"]
        if not re.fullmatch(r"[0-9]{1,20}", run_id):
            raise ValueError("preflight-run")
        result = probe(unique_name="nico-pdf-empty-" + run_id + "-0",
                       run_id=run_id, sha=os.environ["GITHUB_SHA"])
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        print('{"status":"empty-container-capability-held"}')
        raise SystemExit(1) from None
