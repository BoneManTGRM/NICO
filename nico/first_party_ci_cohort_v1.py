"""Count exact-tree inputs selected by the reviewed NICO-owned CI contract."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable
import re
import selectors
import subprocess
import time

_VERSION = "nico.first-party-ci-cohort.v1"
_REPOSITORY = "https://github.com/bonemantgrm/nico"
_SELECTOR_PATH = b".github/workflows/nico-ci.yml"
# The pinned selector uses Path("tests").rglob("test_*.py") to create shards.
_SELECTOR_OID = b"84ebf237add5880227c403dc921ea1ba20486bcc"
_LIMIT = 256 * 1024
_BUDGET = 1.0
_OID = re.compile(r"[0-9a-f]{40}")
_REGULAR = {b"100644", b"100755"}


def _tree_bytes(checkout: Path, tree: str, env: dict[str, str]) -> bytes:
    exact_env = {**env, "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1",
                 "GIT_LITERAL_PATHSPECS": "1"}
    deadline = time.monotonic() + _BUDGET
    with subprocess.Popen(
        ["git", "ls-tree", "-r", "-z", "-l", "--full-tree", tree, "--",
         _SELECTOR_PATH.decode("ascii"), "tests"],
        cwd=checkout, env=exact_env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False,
    ) as proc:
        data = bytearray()
        assert proc.stdout is not None
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError("ci_cohort_deadline")
                    part = os.read(proc.stdout.fileno(), min(65536, _LIMIT + 1 - len(data)))
                    if not part:
                        break
                    data.extend(part)
                    if len(data) > _LIMIT:
                        raise ValueError("ci_cohort_bound")
            if proc.wait(timeout=max(0.001, deadline - time.monotonic())):
                raise ValueError("ci_cohort_read_failed")
            if time.monotonic() >= deadline:
                raise TimeoutError("ci_cohort_deadline")
            return bytes(data)
        finally:
            if proc.poll() is None:
                proc.kill()


def collect_first_party_ci_cohort(checkout: Path, *, repository: str, verified_commit: str,
                                  verified_tree: str, env: dict[str, str],
                                  _observe_membership: Callable[
                                      [tuple[tuple[bytes, bytes, bytes, int], ...]], None
                                  ] | None = None) -> dict:
    """Use an upstream verified tuple; optional observer is a trusted local caller only.

    Its callback receives ordered (path, mode, blob_oid, size) values in process,
    never in the returned receipt. Do not bind this callback from run input.
    """
    missing = {"artifact_schema": _VERSION, "status": "unavailable",
               "analysis_observed": False}
    if (not isinstance(repository, str) or repository.rstrip("/").casefold() != _REPOSITORY
            or not all(isinstance(oid, str) and _OID.fullmatch(oid) and oid != "0" * 40
                       for oid in (verified_commit, verified_tree))):
        return {**missing, "reason": "owned_exact_source_required"}
    bound = {"repository": _REPOSITORY, "commit_sha": verified_commit, "tree_sha": verified_tree}
    try:
        raw = _tree_bytes(checkout, verified_tree, env)
        if raw and not raw.endswith(b"\0"):
            raise ValueError("ci_cohort_malformed")
        selector_ok = False
        rows = {}
        for entry in raw.split(b"\0")[:-1]:
            header, path = entry.split(b"\t", 1)
            mode, kind, oid, size = header.split()
            if path == _SELECTOR_PATH:
                selector_ok = (mode in _REGULAR and kind == b"blob" and oid == _SELECTOR_OID)
                continue
            name = path.rsplit(b"/", 1)[-1]
            if (path.startswith(b"tests/") and name.startswith(b"test_")
                    and name.endswith(b".py") and mode in _REGULAR and kind == b"blob"):
                if (path in rows or not re.fullmatch(rb"[0-9a-f]{40}", oid)
                        or not re.fullmatch(rb"[0-9]{1,20}", size)):
                    raise ValueError("ci_cohort_malformed")
                rows[path] = (mode, oid, int(size))
        if not selector_ok:
            return {**missing, **bound, "reason": "reviewed_ci_selector_not_present"}
        digest = hashlib.sha256()
        for field in (bound["repository"], verified_commit, verified_tree, _SELECTOR_OID.decode("ascii")):
            digest.update(field.encode("ascii") + b"\0")
        membership = tuple((path, mode, oid, size) for path, (mode, oid, size) in sorted(rows.items()))
        for path, mode, oid, size in membership:
            digest.update(mode + b" " + oid + b" " + str(size).encode("ascii") + b"\t" + path + b"\0")
        receipt = {**bound, "artifact_schema": _VERSION, "status": "eligible_population_verified",
                "selector_blob_oid": _SELECTOR_OID.decode("ascii"),
                "eligible_files": len(rows), "eligible_inventory_sha256": digest.hexdigest(),
                "analysis_observed": False}
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        return {**missing, **bound, "reason": "bounded_ci_inventory_unavailable"}
    # Callback errors are not acquisition errors and must not be relabeled.
    if _observe_membership is not None:
        _observe_membership(membership)
    return receipt
