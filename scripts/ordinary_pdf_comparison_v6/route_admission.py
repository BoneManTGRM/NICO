"""Fail-closed entry guard for one proposed GitHub Actions comparison."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess

REPO = "BoneManTGRM/NICO"
REPO_ID = "1282576027"
OWNER_ID = "235159333"
BRANCH = "release/ordinary-production-promotion-v22"
REF = "refs/heads/" + BRANCH
BASE = "bb832500af802c18477fbc24eb6577930008a257"
OID = re.compile(r"[0-9a-f]{40}", re.ASCII)


def _object(value):
    return type(value) is str and OID.fullmatch(value) is not None


def checked_source(root, environment, independently_approved_sha):
    # The exact SHA arrives from a separately protected release decision,
    # never from event fields alone or a candidate-controlled status output.
    env = environment
    from squash_admission import CANDIDATE_REF, MAIN, MIRROR, checked_candidate, checked_push
    candidate = env.get("GITHUB_REF") == CANDIDATE_REF
    successor = candidate or env.get("GITHUB_REF") in (MAIN, MIRROR)
    fixed = {"GITHUB_REPOSITORY": REPO, "GITHUB_REPOSITORY_ID": REPO_ID,
             "GITHUB_ACTOR_ID": OWNER_ID, "GITHUB_ACTOR": "BoneManTGRM",
             "GITHUB_TRIGGERING_ACTOR": "BoneManTGRM", "GITHUB_EVENT_NAME": "push",
             "GITHUB_RUN_ATTEMPT": "1", "GITHUB_REF": env["GITHUB_REF"] if successor else REF, "ImageOS": "ubuntu24"}
    if (not _object(independently_approved_sha)
            or env.get("GITHUB_SHA") != independently_approved_sha
            or any(env.get(k) != v for k, v in fixed.items())):
        raise ValueError("comparison-workflow-identity")
    fd = os.open(env["GITHUB_EVENT_PATH"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("comparison-event-file")
        raw = f.read(1024 * 1024 + 1)
    if not 0 < len(raw) <= 1024 * 1024:
        raise ValueError("comparison-event-size")
    event = json.loads(raw)
    if not successor and (event.get("ref") != REF or event.get("before") != "0" * 40
            or event.get("after") != independently_approved_sha
            or event.get("created") is not True or event.get("forced") is not False
            or event.get("deleted") is not False
            or str(event.get("repository", {}).get("id")) != REPO_ID
            or event.get("repository", {}).get("full_name") != REPO
            or str(event.get("sender", {}).get("id")) != OWNER_ID):
        raise ValueError("comparison-first-push")

    root = Path(root).resolve(strict=True)
    local_env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
                 "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1",
                 "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
    def git(*args):
        return subprocess.check_output(
            ["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
            cwd=root, env=local_env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=12,
        ).decode("utf-8").strip()

    if successor:
        def raw_git(*args):
            return subprocess.check_output(
                ["/usr/bin/git", "--no-optional-locks", *args], cwd=root, env=local_env,
                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12)
        guard = checked_candidate if candidate else checked_push
        guard(env, event, raw_git)
    if (git("rev-parse", "--show-toplevel") != str(root)
            or git("rev-parse", "HEAD") != independently_approved_sha
            or (not successor and git("show", "-s", "--format=%P", "HEAD") != BASE)
            or git("status", "--porcelain=v1", "--untracked-files=all") or git("clean", "-ndx")):
        raise ValueError("comparison-clean-checkout")
    observed = env.get("NICO_OBSERVED_QT_TREE")
    if not _object(observed) or git("rev-parse", "HEAD^{tree}") != observed:
        raise ValueError("comparison-release-tree")
    return observed
