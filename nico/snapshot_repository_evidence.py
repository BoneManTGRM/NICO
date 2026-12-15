from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import selectors
import signal
import subprocess
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TYPE_CHECKING
from urllib.parse import quote

if TYPE_CHECKING:
    from nico.ordinary_coverage_collector_v1 import OrdinaryCoverageCall

from nico import ordinary_architecture_approval, ordinary_architecture_receipt, ordinary_workflow_receipt
from nico import repository_snapshot as snapshot_capture
from nico.full_assessment_ci_evidence import collect_ci_runtime_evidence
from nico.full_assessment_complexity_evidence import SOURCE_SUFFIXES, _is_source_path, collect_complexity_evidence
from nico.hosted_assessment import (
    KNOWN_FILE_PATHS,
    MAX_FILE_BYTES,
    MAX_TEXT_FILES,
    GitHubAssessmentClient,
    collect_dependencies,
    should_fetch_path,
)
from nico.source_signal_analysis_v2 import analyze_source_signals
from nico.source_architecture_evidence_v1 import analyze_source_architecture
from nico.repository_profile_coverage_v1 import profile_coverage
from nico.storage import STORE, StorageAdapter

DEFAULT_TIMEFRAME_DAYS = 180
_EMPTY_GIT_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEPENDENCY_MANIFEST_NAMES = {
    "requirements.txt", "pyproject.toml", "Pipfile", "Pipfile.lock", "poetry.lock",
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
}
LOCKFILE_NAMES = {"Pipfile.lock", "poetry.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}
DEPLOYMENT_NAMES = {"Dockerfile", "Procfile", "render.yaml", "railway.json", "railway.toml", "fly.toml", "vercel.json"}
WORKFLOW_COMMANDS = ["pytest", "npm test", "npm run lint", "npm run build", "next build", "eslint", "mypy", "ruff", "semgrep", "bandit"]


def _bounded_git_bytes(git_dir, environment, arguments, *, limit, deadline, data=None,
                       checkpoint=None, local_cat_file_only=False, local_tree_only=False):
    """Read trusted Git output with a byte ceiling and one aggregate deadline."""
    if checkpoint is not None:
        checkpoint()
    if time.monotonic() >= deadline:
        raise ValueError("input_acquisition_timed_out")
    if local_cat_file_only or local_tree_only:
        args = tuple(arguments)
        if local_cat_file_only:
            if local_tree_only or args != ("cat-file", "--batch"):
                raise ValueError("local_git_overflow_command_mismatch")
        elif (len(args) != 5 or args[:4] != ("ls-tree", "-r", "-z", "-l")
              or type(args[4]) is not str or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", args[4])):
            raise ValueError("local_git_inventory_command_mismatch")
        # Git 2.39 understands the transport allowlist but not the 2.45
        # --no-lazy-fetch CLI flag. No transport is allowed, even if an older
        # Git ignores the lazy-fetch environment option.
        command = ["git", "--no-replace-objects", *args]
        command_env = {**environment, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"}
    else:
        command = ["git", "--no-replace-objects", "--no-lazy-fetch", *arguments]
        command_env = environment
    process = subprocess.Popen(
        command, cwd=str(git_dir), env=command_env,
        stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
        shell=False, bufsize=0,
    )
    result = bytearray()
    pending = memoryview(data or b"")
    try:
        with selectors.DefaultSelector() as ready:
            os.set_blocking(process.stdout.fileno(), False)
            ready.register(process.stdout, selectors.EVENT_READ)
            if process.stdin is not None:
                if pending:
                    os.set_blocking(process.stdin.fileno(), False)
                    ready.register(process.stdin, selectors.EVENT_WRITE)
                else:
                    process.stdin.close()
            while ready.get_map():
                if checkpoint is not None:
                    checkpoint()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("input_acquisition_timed_out")
                for key, _ in ready.select(min(remaining, 0.1)):
                    if key.fileobj is process.stdout:
                        chunk = os.read(key.fd, min(65536, limit - len(result) + 1))
                        if not chunk:
                            ready.unregister(key.fileobj)
                        else:
                            result.extend(chunk)
                            if len(result) > limit:
                                raise ValueError("input_output_budget_exceeded")
                    else:
                        try:
                            count = os.write(key.fd, pending[:65536])
                        except BrokenPipeError:
                            count = len(pending)
                        pending = pending[count:]
                        if not pending:
                            ready.unregister(key.fileobj)
                            process.stdin.close()
            if process.wait(timeout=max(0.001, deadline - time.monotonic())) != 0:
                raise ValueError("input_git_read_failed")
        if checkpoint is not None:
            checkpoint()
        return bytes(result)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("input_acquisition_timed_out") from exc
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
        process.stdout.close()
        if process.stdin is not None:
            process.stdin.close()


def materialize_exact_git_inputs(
    *, git_dir: Path, commit_sha: str,
    expected_tree_sha: str, inputs: dict[str, str], destination: Path,
    max_files: int, max_file_bytes: int, max_total_bytes: int, timeout_seconds: int,
    checkpoint=None,
) -> dict[str, Any]:
    """Materialize required raw blobs from an acquired Git store, without checkout.

    The caller owns the private destination parent and authorizes acquisition
    separately. This does not fetch, execute source, follow links or grant run
    authority. The input population is not an analyzed-target denominator.
    Existing report-text profiling remains a separate projection of Git bytes.
    """
    from pathlib import PurePosixPath
    import io

    if (not isinstance(commit_sha, str) or not snapshot_capture._EXACT_SHA_RE.fullmatch(commit_sha)
            or not isinstance(expected_tree_sha, str)
            or not snapshot_capture._EXACT_SHA_RE.fullmatch(expected_tree_sha)):
        raise ValueError("input_revision_or_tree_invalid")
    ceilings = ((max_files, 20000), (max_file_bytes, 16 * 1024 * 1024),
                (max_total_bytes, 150_000_000), (timeout_seconds, 300))
    if any(type(value) is not int or not 1 <= value <= maximum for value, maximum in ceilings):
        raise ValueError("input_budget_invalid")
    if not isinstance(inputs, dict) or not inputs or len(inputs) > max_files:
        raise ValueError("input_budget_exceeded")
    inputs = dict(inputs)
    for path, digest in inputs.items():
        if (not isinstance(path, str) or not path or len(path) > 1000
                or path.startswith("/") or ":" in path or "\\" in path
                or any(ord(char) < 32 or ord(char) == 127 for char in path)
                or PurePosixPath(path).as_posix() != path
                or any(part in {".", "..", ".git"} for part in path.split("/"))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("input_path_or_digest_invalid")
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("input_destination_exists")
    parent = destination.parent.resolve(strict=True)
    owner = parent.stat()
    if owner.st_uid != os.getuid() or owner.st_mode & 0o022:
        raise ValueError("input_destination_parent_not_private")
    deadline = time.monotonic() + timeout_seconds
    environment = snapshot_capture._git_environment(parent)
    # This stage reads the already acquired object database only. Missing Git
    # objects must fail rather than silently invoking transport during handoff.
    environment["GIT_NO_LAZY_FETCH"] = "1"

    def git(*arguments, limit, data=None):
        return _bounded_git_bytes(git_dir, environment, arguments, limit=limit,
                                  deadline=deadline, data=data, checkpoint=checkpoint)

    identity = git("show", "-s", "--format=%H%x00%T", commit_sha, limit=200).strip().split(b"\0")
    if identity != [commit_sha.lower().encode(), expected_tree_sha.lower().encode()]:
        raise ValueError("input_revision_or_tree_mismatch")
    listing = git("ls-tree", "-r", "-z", "-l", commit_sha, limit=8 * 1024 * 1024)
    if not listing.endswith(b"\0"):
        raise ValueError("input_tree_listing_incomplete")
    entries = {}
    for row in listing.split(b"\0")[:-1]:
        try:
            metadata, raw_path = row.split(b"\t", 1)
            mode, kind, oid, size = metadata.split()
            path = raw_path.decode("utf-8", errors="strict")
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("input_tree_listing_invalid") from exc
        if path in entries or not re.fullmatch(b"[0-9a-f]{40}", oid):
            raise ValueError("input_tree_listing_invalid")
        entries[path] = (mode, kind, oid, size)
    selected = []
    total = 0
    for path in sorted(inputs):
        if path not in entries:
            raise ValueError("input_required_path_missing")
        mode, kind, oid, size = entries[path]
        if mode not in {b"100644", b"100755"} or kind != b"blob":
            raise ValueError("input_type_unsupported")
        if not size.isdigit():
            raise ValueError("input_blob_size_invalid")
        size = int(size)
        total += size
        if size > max_file_bytes or total > max_total_bytes:
            raise ValueError("input_budget_exceeded")
        selected.append((path, oid, size))
    raw = git("cat-file", "--batch", limit=total + len(selected) * 128,
              data=b"\n".join(oid for _, oid, _ in selected) + b"\n")
    stream = io.BytesIO(raw)
    with tempfile.TemporaryDirectory(prefix=".nico-inputs-", dir=parent) as temporary:
        stage = Path(temporary) / "inputs"
        stage.mkdir(mode=0o700)
        for path, oid, size in selected:
            if checkpoint is not None:
                checkpoint()
            if stream.readline() != oid + b" blob " + str(size).encode() + b"\n":
                raise ValueError("input_blob_header_mismatch")
            content = stream.read(size)
            if len(content) != size or stream.read(1) != b"\n":
                raise ValueError("input_blob_truncated")
            # Git's existing object format uses SHA1 for compatibility. The
            # separately frozen SHA256 below remains the content security check.
            actual_object = hashlib.sha1(b"blob " + str(size).encode() + b"\0" + content,
                                         usedforsecurity=False).hexdigest()
            if actual_object.encode() != oid or hashlib.sha256(content).hexdigest() != inputs[path]:
                raise ValueError("input_digest_mismatch")
            if content.startswith(b"version https://git-lfs.github.com/spec/v1"):
                raise ValueError("input_type_unsupported")
            output = stage / path
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with output.open("xb") as handle:
                handle.write(content)
            output.chmod(0o444)
        if stream.read(1):
            raise ValueError("input_blob_population_mismatch")
        if checkpoint is not None:
            checkpoint()
        if time.monotonic() >= deadline:
            raise ValueError("input_acquisition_timed_out")
        try:
            destination.mkdir(mode=0o700)  # exclusive reservation; never reuse caller data
        except FileExistsError as exc:
            raise ValueError("input_destination_exists") from exc
        try:
            os.replace(stage, destination)
        except BaseException:
            destination.rmdir()
            raise
    membership = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    return {"schema": "nico.exact_git_input_materialization.v1",
        "commit_sha": commit_sha.lower(), "tree_sha": expected_tree_sha.lower(),
        "inputs": inputs, "population_sha256": hashlib.sha256(membership).hexdigest(),
        "required_count": len(inputs), "materialized_count": len(inputs), "source_bytes": total,
        "analyzed_count": None, "authorized": False, "assessed_code_executed": False}


def _store(store: StorageAdapter | None = None) -> StorageAdapter:
    return store or STORE


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _short(value: Any, limit: int = 180) -> str:
    return " ".join(str(value or "").split())[:limit]


def _id(prefix: str, run_id: str, repository: str, snapshot_id: str) -> str:
    digest = hashlib.sha256(f"{prefix}|{run_id}|{repository}|{snapshot_id}".encode()).hexdigest()[:20]
    return f"evidence_{prefix}_{digest}"


def _safe_note(label: str, error: Any) -> str:
    lowered = str(error or "").lower()
    if "429" in lowered or "rate" in lowered:
        return f"{label} was unavailable because the GitHub API rate limit was reached."
    if "401" in lowered or "403" in lowered:
        return f"{label} was unavailable because the GitHub credential or installation lacks required read access."
    if "404" in lowered:
        return f"{label} was unavailable through the authorized GitHub API scope."
    return f"{label} was unavailable through the GitHub API."


def _provider_access_observation(
    client: Any,
) -> tuple[bool, str, bool | None]:
    credential_used = getattr(client, "credential_used", None)
    access_mode = str(getattr(client, "access_mode", "") or "").strip()
    valid = (
        (access_mode == "anonymous_public" and credential_used is False)
        or (
            access_mode == "authenticated_read_only"
            and credential_used is True
        )
    )
    if not valid:
        return False, "", None
    return True, access_mode, credential_used


def _client_for_context(
    context: dict[str, Any],
    client: GitHubAssessmentClient | None,
) -> GitHubAssessmentClient:
    """Bind evidence acquisition to the access mode frozen at public intake."""

    if client is not None:
        return client
    active = GitHubAssessmentClient()
    if (
        str(context.get("provider_access_mode") or "").strip()
        == "anonymous_public"
        and context.get("provider_credential_used") is False
    ):
        active.headers = {
            key: value
            for key, value in active.headers.items()
            if str(key).casefold() != "authorization"
        }
        active.credential_used = False
        active.access_mode = "anonymous_public"
    return active


def _capability(
    capability: str,
    state: str,
    reason: str = "",
) -> dict[str, str]:
    return {
        "capability": capability,
        "state": state,
        "reason": _short(reason, 240),
    }


def _collection_capability(
    capability: str,
    values: list[dict[str, Any]],
    error: str | None,
    *,
    credential_used: bool,
    label: str,
) -> dict[str, str]:
    if error:
        lowered = str(error).casefold()
        if "429" in lowered or "rate" in lowered:
            state = "rate_limited"
        elif any(code in lowered for code in ("401", "403", "404")):
            state = (
                "unavailable_permission"
                if credential_used
                else "unavailable_authentication"
            )
        else:
            state = "collection_failed"
        return _capability(capability, state, _safe_note(label, error))
    if values:
        return _capability(capability, "supported")
    return _capability(capability, "supported_empty")


def _exact_source_identity(
    repository: str,
    commit_sha: str,
    tree_sha: str,
    tree_paths: list[str],
    retained_paths: list[str],
) -> tuple[str, list[str]]:
    if not (repository and commit_sha and tree_sha and tree_paths):
        return "", []
    material = json.dumps(
        {
            "provider": "github",
            "repository": repository,
            "commit_sha": commit_sha,
            "tree_sha": tree_sha,
            "tree_paths": sorted(set(tree_paths)),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    fingerprint = "sha256:" + hashlib.sha256(material).hexdigest()
    locators = [
        (
            f"https://github.com/{quote(repository, safe='/')}/blob/"
            f"{quote(commit_sha, safe='')}/{quote(path, safe='/')}"
        )
        for path in sorted(set(retained_paths))[:MAX_TEXT_FILES]
    ]
    return fingerprint, locators


def _get_json(client: Any, repository: str, path: str, params: dict[str, Any] | None = None) -> tuple[Any | None, str | None]:
    return client.get_json(client.repo_url(repository, path), params)


def _contents(client: Any, repository: str, path: str, ref: str) -> tuple[Any | None, str | None]:
    suffix = f"/contents/{quote(path, safe='/')}" if path else "/contents"
    return _get_json(client, repository, suffix, {"ref": ref})


def _raw_file(client: Any, repository: str, path: str, ref: str) -> tuple[bytes | None, str | None]:
    value, error = _contents(client, repository, path, ref)
    if error:
        return None, error
    if not isinstance(value, dict) or value.get("type") != "file":
        return None, f"{path} is not a file at the captured commit."
    try:
        if int(value.get("size") or 0) > MAX_FILE_BYTES:
            return None, f"{path} exceeds the hosted text-inspection limit."
        raw = base64.b64decode(''.join((value.get("content") or "").split()), validate=True)
        if len(raw) > MAX_FILE_BYTES:
            return None, f"{path} exceeds the hosted text-inspection limit."
        return raw, None
    except Exception:
        return None, f"{path} could not be decoded at the captured commit."


def _text_file(client: Any, repository: str, path: str, ref: str) -> tuple[str | None, str | None]:
    raw, error = _raw_file(client, repository, path, ref)
    return (raw.decode('utf-8', errors='replace') if raw is not None else None), error


def _matches_recursive_tree(entries: dict[str, dict], root_sha: str) -> bool:
    """Check the provider's complete listing against the captured Git tree object.

    Each directory must be present and its immediate children must reproduce
    its object ID. A copied root SHA cannot hide an omitted workflow or subtree.
    """
    directories = {"": root_sha}
    directories.update({path: row["sha"] for path, row in entries.items() if row["type"] == "tree"})
    children: dict[str, list[tuple[bytes, bytes]]] = {path: [] for path in directories}
    for path, row in entries.items():
        parent, _, name = path.rpartition("/")
        if parent not in directories:
            return False
        try:
            raw = name.encode("utf-8")
        except UnicodeEncodeError:
            return False
        # Git sorts a directory as if its name had a trailing slash.
        key = raw + (b"/" if row["type"] == "tree" else b"")
        mode = row["mode"].lstrip("0").encode("ascii")
        children[parent].append((key, mode + b" " + raw + b"\0" + bytes.fromhex(row["sha"])))
    for path, oid in directories.items():
        content = b"".join(record for _, record in sorted(children[path]))
        header = b"tree " + str(len(content)).encode("ascii") + b"\0"
        if hashlib.sha1(header + content, usedforsecurity=False).hexdigest() != oid:
            return False
    return True


def _complete_api_inventory(value, error, entries, valid, snapshot) -> bool:
    return (
        error is None and valid and isinstance(value, dict)
        and isinstance(value.get("tree"), list) and value.get("truncated") is False
        and bool(snapshot.get("tree_sha")) and value.get("sha") == snapshot["tree_sha"]
        and all(snapshot_capture._EXACT_SHA_RE.fullmatch(row["sha"]) and row["sha"].strip("0")
                for row in entries.values())
        and _matches_recursive_tree(entries, snapshot["tree_sha"])
    )


def _profile(client: Any, repository: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    commit_sha = str(snapshot.get("commit_sha") or "")
    tree_ref = str(snapshot.get("tree_sha") or commit_sha)
    tree_value, tree_error = _get_json(client, repository, f"/git/trees/{quote(tree_ref, safe='')}", {"recursive": "1"})
    tree = tree_value.get("tree") if isinstance(tree_value, dict) and isinstance(tree_value.get("tree"), list) else []
    root, root_error = _contents(client, repository, "", commit_sha)
    root_items = [str(item.get("name") or "") for item in root if isinstance(item, dict)] if isinstance(root, list) else []
    unavailable: list[str] = []
    if tree_error or not tree:
        unavailable.append(_safe_note("Captured-commit recursive file tree", tree_error))
    if root_error:
        unavailable.append(_safe_note("Captured-commit root listing", root_error))

    valid_entries = {}
    invalid_paths: set[str] = set()
    inventory_paths: set[str] = set()
    seen: set[str] = set()
    inventory_valid = True
    for item in tree:
        path = item.get("path") if isinstance(item, dict) else None
        if (not isinstance(path, str) or not path or path.startswith("/")
                or any(part in {"", ".", ".."} for part in path.split("/")) or "\x00" in path):
            inventory_valid = False
            continue
        if item.get("type") != "tree":
            inventory_paths.add(path)
        kind, mode, object_id = item.get("type"), item.get("mode"), item.get("sha")
        modes = {"blob": {"100644", "100755", "120000"}, "commit": {"160000"}, "tree": {"040000"}}
        valid = (path not in seen and isinstance(kind, str) and isinstance(mode, str)
                 and mode in modes.get(kind, set())
                 and isinstance(object_id, str) and snapshot_capture._SHA_RE.fullmatch(object_id)
                 and (kind != "blob" or (type(item.get("size")) is int and item["size"] >= 0)))
        seen.add(path)
        if not valid:
            inventory_valid = False
            invalid_paths.add(path)
            valid_entries.pop(path, None)
        elif path not in invalid_paths:
            valid_entries[path] = item
    blobs = [item for item in valid_entries.values() if item["type"] == "blob"]
    submodules = [{"path": str(item["path"]), "commit_sha": item.get("sha")}
                  for item in valid_entries.values() if item["type"] == "commit"]
    symlink_paths = {str(item["path"]) for item in blobs if item.get("mode") == "120000"}
    lfs_entries: list[dict[str, Any]] = []
    sizes = {str(item["path"]): int(item.get("size") or 0) for item in blobs}
    from nico.full_source_archive_profile_v1 import _eligible
    candidates = [path for path in KNOWN_FILE_PATHS if path in sizes]
    inventory_complete = _complete_api_inventory(tree_value, tree_error, valid_entries, inventory_valid, snapshot)
    if inventory_complete:
        candidates.extend(path for path in sorted(sizes.keys() - set(candidates) - symlink_paths)
                          if sizes[path] <= MAX_FILE_BYTES
                          and ordinary_architecture_receipt.is_architecture_manifest(path))
    priority = set(candidates)
    candidates.extend(path for path in sorted(sizes.keys() - priority)
                      if (should_fetch_path(path, sizes[path]) or (_eligible(path) and sizes[path] <= MAX_FILE_BYTES)))
    files: dict[str, str] = {}
    raw_records: dict[str, dict] = {}
    from nico.snapshot_execution_inputs import raw_input_record, matches_tree
    unavailable_paths: list[str] = sorted(invalid_paths | symlink_paths | {row["path"] for row in submodules})
    from nico.full_source_archive_profile_v1 import lfs_pointer_entry
    workflow_bytes = {}
    for path in candidates[:MAX_TEXT_FILES]:
        if path in symlink_paths:
            continue
        if ordinary_workflow_receipt.workflow_path(path):
            from nico.assessment_network_budget import _snapshot_verified_file

            verified, error = _snapshot_verified_file(client, repository, path, commit_sha, valid_entries[path])
            raw = verified[0] if verified is not None else None
        else:
            raw, error = _raw_file(client, repository, path, commit_sha)
        if raw is not None:
            if ordinary_workflow_receipt.workflow_path(path):
                workflow_bytes[path] = raw
            text = raw.decode('utf-8', errors='replace')
            pointer = lfs_pointer_entry(path, text)
            if pointer is not None:
                lfs_entries.append(pointer)
                unavailable_paths.append(path)
            else:
                files[path] = text
                record = raw_input_record(raw)
                if matches_tree(record, valid_entries[path]):
                    raw_records[path] = record
        else:
            unavailable_paths.append(path)
            unavailable.append(_safe_note(f"Captured-commit file {path}", error))
    return {
        "files": files,
        "raw_input_records": raw_records,
        "raw_input_selected_paths": sorted(candidates[:MAX_TEXT_FILES]),
        "raw_blob_inventory": valid_entries,
        "workflow_bytes": workflow_bytes,
        # Absence of the provider's truncation flag is not proof of completeness.
        "inventory_complete": inventory_complete,
        "tree_paths": sorted(inventory_paths),
        "root_items": root_items,
        "unavailable": sorted(set(unavailable)),
        "unavailable_paths": sorted(unavailable_paths),
        "submodule_entries": submodules,
        "symlink_paths_not_followed": sorted(symlink_paths),
        "lfs_pointer_entries": lfs_entries,
        "size_excluded_paths": sorted(path for path, size in sizes.items() if size > MAX_FILE_BYTES),
        "tree_sha": (
            str(tree_value.get("sha") or "").strip().lower()
            if isinstance(tree_value, dict)
            else ""
        ),
        "tree_truncated": (
            bool(tree_value.get("truncated"))
            if isinstance(tree_value, dict)
            else False
        ),
        "tree_collection_succeeded": (
            tree_error is None
            and inventory_valid
            and isinstance(tree_value, dict)
            and isinstance(tree_value.get("tree"), list)
        ),
    }


def _extra_local_workflows(git_dir, environment, inventory, selected, spare, deadline):
    """Read receipt-only blobs from spare primary time and bytes, never from a remote."""
    import io

    if spare <= 0 or time.monotonic() >= deadline:
        return {}
    direct = sorted(p for p in inventory if ordinary_workflow_receipt.workflow_path(p))
    planned = []
    limit = 0
    for path in direct[:ordinary_workflow_receipt.MAX_WORKFLOW_FILES]:
        row = inventory[path]
        if path in selected or row["type"] != "blob" or row["mode"] not in ("100644", "100755"):
            continue
        size = row["size"]
        if size > ordinary_workflow_receipt.MAX_WORKFLOW_BYTES or limit + size + 128 > spare:
            continue
        planned.append((path, row["sha"].encode("ascii"), size))
        limit += size + 128
    if not planned:
        return {}
    try:
        stream = io.BytesIO(_bounded_git_bytes(
            git_dir, environment, ("cat-file", "--batch"), limit=limit, deadline=deadline,
            data=b"".join(oid + b"\n" for _, oid, _ in planned), local_cat_file_only=True,
        ))
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    result = {}
    for path, oid, size in planned:
        if time.monotonic() >= deadline:
            return {}
        header = stream.readline()
        if header == oid + b" missing\n":
            continue
        if header != oid + b" blob " + str(size).encode("ascii") + b"\n":
            return {}
        content = stream.read(size)
        if len(content) != size or stream.read(1) != b"\n":
            return {}
        if ordinary_workflow_receipt.verified_text(content, inventory[path]["sha"]) is not None:
            result[path] = content
    return {} if stream.read(1) or time.monotonic() >= deadline else result


def _public_git_profile(
    repository: str,
    commit_sha: str,
    expected_tree_sha: str,
    *,
    stage_capture_client: object | None = None,
    allow_local_coverage_overflow: bool = False,
    architecture: ordinary_architecture_receipt.ArchitectureOverflow | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Read bounded exact-revision source evidence without API quota or credentials."""

    if not snapshot_capture._SAFE_REPOSITORY_RE.fullmatch(repository):
        return None, "public_git_invalid_repository"
    if not snapshot_capture._EXACT_SHA_RE.fullmatch(commit_sha):
        return None, "public_git_invalid_commit_sha"
    if expected_tree_sha and not snapshot_capture._SHA_RE.fullmatch(expected_tree_sha):
        return None, "public_git_invalid_tree_sha"

    # Only the admitted anonymous stage may opt in, using the same client
    # object as its live stage-local authority gate. Never infer authority
    # from a public checkout, its report, or the supplied repository name.
    sidecar = None
    if stage_capture_client is not None and expected_tree_sha and repository.casefold() == "bonemantgrm/nico":
        from nico.stage_local_snapshot_capture_v1 import current_capture
        from nico.exact_source_python_measurement_v1 import _MAX_ENTRIES
        sidecar = current_capture()
    from nico.ordinary_requester_capture_lease_v1 import remaining_ordinary_capture_seconds

    def run_git(*args, timeout, **kwargs):
        remaining = remaining_ordinary_capture_seconds()
        if remaining is not None:
            timeout = min(timeout, remaining)
        if timeout <= 0:
            raise TimeoutError("ordinary_capture_claim_expired")
        return subprocess.run(*args, timeout=timeout, **kwargs)

    repository_url = f"https://github.com/{repository}.git"
    try:
        with tempfile.TemporaryDirectory(prefix="nico-public-evidence-") as temporary:
            workspace = Path(temporary)
            git_dir = workspace / "repository.git"
            git_dir.mkdir(mode=0o700)
            environment = snapshot_capture._git_environment(workspace)

            initialized = snapshot_capture._git_init_bare(
                git_dir,
                environment,
                runner=run_git,
            )
            if initialized.returncode != 0:
                return None, "public_git_initialize_failed"
            snapshot_capture._configure_public_origin(git_dir, repository_url)
            fetched = snapshot_capture._git_fetch_exact_sha(
                git_dir,
                commit_sha,
                environment,
                runner=run_git,
            )
            if fetched.returncode != 0:
                return None, "public_git_exact_sha_fetch_failed"
            from nico import scanner_worker as scanner_base

            history_observation = scanner_base.repository_size_observation(git_dir, bare=True)
            if history_observation["exceeded_limits"]:
                return None, "public_git_history_size_limit_exceeded"
            if not history_observation["inventory_complete"]:
                return None, "public_git_history_size_unverified"

            identity = run_git(
                ["git", "show", "-s", "--format=%H%x00%T", "FETCH_HEAD"],
                cwd=str(git_dir),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                shell=False,
                env=environment,
            )
            identity_parts = identity.stdout.rstrip("\n").split("\x00", 1)
            if identity.returncode != 0 or len(identity_parts) != 2:
                return None, "public_git_commit_description_failed"
            actual_commit, actual_tree = (
                identity_parts[0].strip().lower(),
                identity_parts[1].strip().lower(),
            )
            if actual_commit != commit_sha.lower():
                return None, "public_git_commit_mismatch"
            if not snapshot_capture._SHA_RE.fullmatch(actual_tree):
                return None, "public_git_tree_sha_invalid"
            if expected_tree_sha and actual_tree != expected_tree_sha.lower():
                return None, "public_git_tree_mismatch"

            include_trees = sidecar is not None
            listing = run_git(
                ["git", "ls-tree", "-r", *(["-t"] if include_trees else []), "-z", "-l", "FETCH_HEAD"],
                cwd=str(git_dir),
                capture_output=True,
                timeout=30,
                check=False,
                shell=False,
                env=environment,
            )
            if listing.returncode != 0:
                return None, "public_git_tree_listing_failed"

            sizes: dict[str, int] = {}
            blob_ids: dict[str, str] = {}
            inventory: dict[str, dict[str, Any]] = {}
            symlink_paths: set[str] = set()
            submodules: list[dict[str, str]] = []
            inventory_paths: set[str] = set()
            directories = {}
            inventory_complete = (
                not listing.stdout if actual_tree == _EMPTY_GIT_TREE else
                listing.stdout.endswith(b"\x00") and not listing.stdout.startswith(b"\x00")
                and b"\x00\x00" not in listing.stdout
            )
            sidecar_entries: dict[str, dict[str, object]] = {}
            sidecar_complete = (sidecar is not None and listing.stdout.endswith(b"\x00")
                                and b"\x00\x00" not in listing.stdout)
            for raw_record in listing.stdout.split(b"\x00"):
                if not raw_record:
                    continue
                if b"\t" not in raw_record:
                    inventory_complete = False
                    continue
                metadata, raw_path = raw_record.split(b"\t", 1)
                fields = metadata.split()
                if len(fields) != 4:
                    inventory_complete = False
                    continue
                try:
                    path = raw_path.decode("utf-8", errors="strict")
                    object_id = fields[2].decode("ascii")
                except (UnicodeDecodeError, ValueError):
                    inventory_complete = False
                    continue
                if (any(part in {"", ".", ".."} for part in path.split("/")) or path in inventory_paths or path in directories
                        or not snapshot_capture._EXACT_SHA_RE.fullmatch(object_id) or not object_id.strip("0")):
                    inventory_complete = False
                    continue
                if include_trees and fields[:2] == [b"040000", b"tree"] and fields[3] == b"-":
                    directories[path] = {"type": "tree", "mode": "040000", "sha": object_id}
                    continue
                inventory_paths.add(path)
                if fields[0] == b"160000" and fields[1] == b"commit":
                    inventory[path] = {"type": "commit", "mode": "160000", "sha": object_id}
                    submodules.append({"path": path, "commit_sha": object_id})
                    continue
                if fields[1] != b"blob" or fields[0] not in {b"100644", b"100755", b"120000"}:
                    inventory_complete = False
                    continue
                try:
                    size = int(fields[3])
                except ValueError:
                    inventory_complete = False
                    continue
                if path and "\x00" not in path and size >= 0:
                    sizes[path] = size
                    blob_ids[path] = object_id
                    inventory[path] = {
                        "type": "blob", "mode": fields[0].decode("ascii"),
                        "sha": object_id, "size": size,
                    }
                    if sidecar is not None and sidecar_complete and (
                        path == ".github/workflows/nico-ci.yml" or path.lower().endswith(SOURCE_SUFFIXES)
                    ):
                        if len(sidecar_entries) >= _MAX_ENTRIES + 1:
                            sidecar_complete = False
                        else:
                            sidecar_entries[path] = {
                                "type": "blob", "mode": fields[0].decode("ascii"),
                                "sha": object_id, "size": size,
                            }
                    if fields[0] == b'120000':
                        symlink_paths.add(path)
                else:
                    inventory_complete = False

            if include_trees:
                # Even a record-aligned truncation must not reduce the denominator.
                inventory_complete = inventory_complete and _matches_recursive_tree(
                    {**inventory, **directories}, actual_tree,
                )
            if sidecar is not None:
                sidecar.declare_tree(
                    client=stage_capture_client, repository=repository, commit_sha=actual_commit,
                    tree_sha=actual_tree, complete=inventory_complete and sidecar_complete,
                    entries=sidecar_entries,
                )
                sidecar_entries.clear()
            candidates = [
                path for path in KNOWN_FILE_PATHS
                if path in sizes and sizes[path] <= MAX_FILE_BYTES and path not in symlink_paths
            ]
            if inventory_complete and actual_tree == expected_tree_sha:
                candidates.extend(
                    path for path in sorted(sizes.keys() - set(candidates) - symlink_paths)
                    if sizes[path] <= MAX_FILE_BYTES
                    and ordinary_architecture_receipt.is_architecture_manifest(path)
                )
            candidates.extend(
                path for path in sorted(sizes.keys() - set(candidates) - symlink_paths)
                if should_fetch_path(path, sizes[path])
            )
            files: dict[str, str] = {}
            raw_records: dict[str, dict] = {}
            from nico.snapshot_execution_inputs import raw_input_record
            unavailable: list[str] = []
            unavailable_paths: list[str] = []
            from nico import full_source_archive_profile_v1 as source_policy
            lfs_entries: list[dict[str, Any]] = []
            selected = set(candidates[:MAX_TEXT_FILES])
            source_paths: list[str] = []
            source_bytes = 0
            size_excluded: list[str] = []
            limit_excluded: list[str] = []
            # The separate Python capture can only recover excluded cohorts.
            # Reserve the bounded primary batch for production first, including
            # paths that sort after tests/. Preserve path order within each group.
            paths_to_measure = (
                sorted(sizes, key=lambda name: (not _is_source_path(name), name))
                if sidecar is not None and sidecar.has_admitted_tree()
                else sorted(sizes)
            )
            for path in paths_to_measure:
                if not source_policy._eligible(path) or path in symlink_paths:
                    continue
                if sizes[path] > source_policy.MAX_SOURCE_FILE_BYTES:
                    size_excluded.append(path)
                    continue
                if len(source_paths) >= source_policy.MAX_SOURCE_FILES or source_bytes + sizes[path] > source_policy.MAX_TOTAL_SOURCE_BYTES:
                    limit_excluded.append(path)
                    continue
                source_paths.append(path)
                source_bytes += sizes[path]
            selected.update(source_paths)
            promoted = deferred = ()
            overflow_paths = []
            admitted = (architecture is not None and include_trees and inventory_complete
                        and allow_local_coverage_overflow is True and actual_tree == expected_tree_sha
                        and sidecar.has_admitted_tree() and architecture.live())
            if admitted:
                from nico.anonymous_git_overflow_v1 import balance_text_selection

                overflow_paths = ordinary_architecture_receipt.overflow_paths(inventory, selected)
                promoted, deferred = balance_text_selection(
                    candidates=candidates, source_paths=source_paths, selected=selected, overflow=overflow_paths,
                    inventory=inventory, total_source_bytes=source_policy.MAX_TOTAL_SOURCE_BYTES,
                )
                selected.difference_update(deferred)
                selected.update(promoted)
                overflow_paths = [p for p in overflow_paths if p not in selected]
            ordered = sorted(selected)
            workflow_bytes = {}
            now = time.monotonic()
            remaining = remaining_ordinary_capture_seconds()
            deadline = now + (90 if remaining is None else min(90, remaining))
            spare = source_policy.MAX_TOTAL_SOURCE_BYTES - sum(sizes[path] for path in ordered)
            reuse_ids = {blob_ids[path] for path in overflow_paths}
            primary_objects = {}
            overflow_diagnostic = None
            if sidecar is not None:
                overflow_diagnostic = {"status": (
                    "disabled" if allow_local_coverage_overflow is not True
                    else "empty_primary" if not ordered else "primary_incomplete"
                ), "planned_coverage_frames": 0, "offered_coverage_frames": 0}
            if ordered:
                # Object IDs from the verified tree avoid newline/path ambiguity
                # and process-per-file overhead; requested byte sizes are bounded.
                if admitted:
                    from nico.anonymous_git_overflow_v1 import _read_objects

                    def require_active():
                        if not architecture.live():
                            raise ValueError("ordinary_capture_expired")

                    def read_primary(arguments, *, limit, deadline, data):
                        return _bounded_git_bytes(
                            git_dir, environment, arguments, limit=limit, deadline=deadline, data=data,
                            local_cat_file_only=True, checkpoint=require_active,
                        )

                    # Charge paths separately, request identical Git objects once.
                    requested = {blob_ids[p]: sizes[p] for p in ordered}
                    try:
                        if spare < 0:
                            raise ValueError("ordinary_primary_byte_limit")
                        bodies = _read_objects(requested, deadline, read_primary)
                    except (OSError, TimeoutError, ValueError, subprocess.SubprocessError):
                        bodies = {}
                else:
                    batch = run_git(['git', 'cat-file', '--batch'], cwd=str(git_dir),
                        input=('\n'.join(blob_ids[path] for path in ordered) + '\n').encode('ascii'),
                        capture_output=True, timeout=90, check=False, shell=False, env=environment)
                    import io
                    stream = io.BytesIO(batch.stdout if batch.returncode == 0 else b'')
                original_frames = 0
                for path in ordered:
                    if admitted:
                        content = bodies.get(blob_ids[path])
                        if content is None or len(content) != sizes[path]:
                            continue
                    else:
                        header = stream.readline().split()
                        if header != [blob_ids[path].encode('ascii'), b'blob', str(sizes[path]).encode('ascii')]:
                            break
                        content = stream.read(sizes[path])
                        if len(content) != sizes[path] or stream.read(1) != b'\n':
                            break
                    if blob_ids[path] in reuse_ids:
                        primary_objects[blob_ids[path]] = content
                    if ordinary_workflow_receipt.workflow_path(path):
                        workflow_bytes[path] = content
                    text = content.decode('utf-8', errors='replace')
                    pointer = source_policy.lfs_pointer_entry(path, text)
                    if pointer is not None:
                        lfs_entries.append(pointer)
                    else:
                        record = raw_input_record(content)
                        if record['blob_sha'] != blob_ids[path]:
                            continue
                        original_frames += 1
                        raw_records[path] = record
                        files[path] = text
                        if sidecar is not None:
                            # This is the same verified frame consumed by the
                            # existing text profile; no resampling or second
                            # object read. The stage owns its byte lifetime.
                            sidecar.offer(client=stage_capture_client, path=path, data=content)
                if admitted:
                    bodies.clear()
                primary_complete = admitted and original_frames == len(ordered)
                live_overflow = primary_complete and (architecture is None or architecture.live())
                if primary_complete and not live_overflow:
                    overflow_diagnostic["status"] = "scope_unavailable"
                if live_overflow:
                    from nico.anonymous_git_overflow_v1 import offer_existing_git_overflow

                    def read_local(arguments, *, limit, deadline, data):
                        nonlocal spare
                        spare -= limit
                        return _bounded_git_bytes(
                            git_dir, environment, arguments, limit=limit, deadline=deadline, data=data,
                            local_cat_file_only=True, checkpoint=require_active,
                        )

                    # No retry of primary holes, new fetch, or change to the
                    # original profile. LFS in the primary also disables this.
                    overflow_diagnostic = offer_existing_git_overflow(
                        capture=sidecar, client=stage_capture_client,
                        paths=(path for path in limit_excluded if path not in selected),
                        blob_ids=blob_ids, sizes=sizes,
                        primary_bytes=sum(sizes[path] for path in ordered),
                        total_source_bytes=source_policy.MAX_TOTAL_SOURCE_BYTES,
                        read_bounded_local_git=read_local, primary_objects=primary_objects,
                        acquisition_deadline=deadline,
                        architecture_paths=overflow_paths,
                        observe_architecture=(
                            (lambda bodies, failed: architecture.observe(inventory, bodies, failed))
                            if overflow_paths else None
                        ),
                    )
                unavailable_paths = sorted(selected - set(files))
                unavailable = [f'Exact public Git snapshot file {path} could not be read.' for path in unavailable_paths]

            if remaining_ordinary_capture_seconds() == 0 or (remaining is None and sidecar is not None):
                deadline = 0.0
            workflow_bytes.update(_extra_local_workflows(
                git_dir, environment, inventory, selected, spare, deadline,
            ))
            if overflow_diagnostic is not None:
                overflow_diagnostic.update(
                    promoted_text_paths=len(promoted), deferred_workflows=len(deferred),
                    planned_architecture_paths=len(overflow_paths),
                )
            unavailable_paths = sorted(set(unavailable_paths) | symlink_paths | {row["path"] for row in submodules})
            paths = sorted(inventory_paths)
            return {
                "files": files,
                "raw_input_records": raw_records,
                "raw_input_selected_paths": ordered,
                "raw_blob_inventory": inventory,
                "workflow_bytes": workflow_bytes,
                "inventory_complete": inventory_complete and actual_tree == expected_tree_sha,
                "tree_paths": paths,
                "root_items": sorted({path.split("/", 1)[0] for path in paths}),
                "unavailable": unavailable,
                "unavailable_paths": unavailable_paths,
                "submodule_entries": submodules,
                "symlink_paths_not_followed": sorted(symlink_paths),
                "lfs_pointer_entries": lfs_entries,
                "git_history_observation": history_observation,
                "size_excluded_paths": sorted(set(size_excluded) | {
                    path for path in KNOWN_FILE_PATHS
                    if path in sizes and sizes[path] > MAX_FILE_BYTES and path not in files
                }),
                "source_profile": {"source_files_loaded": len(set(source_paths) & set(files)),
                    "source_bytes_loaded": sum(sizes[path] for path in source_paths if path in files),
                    "limit_excluded_paths": [p for p in limit_excluded if p not in promoted],
                    "size_excluded_paths": size_excluded,
                    "symlink_paths_not_followed": sorted(symlink_paths), "snapshot_commit_sha": actual_commit,
                    "acquisition_method": "exact_tree_git_blob_batch"},
                "profile_limits": {"file_limit": MAX_TEXT_FILES + source_policy.MAX_SOURCE_FILES,
                    "per_file_byte_limit": max(MAX_FILE_BYTES, source_policy.MAX_SOURCE_FILE_BYTES),
                    "source_total_byte_limit": source_policy.MAX_TOTAL_SOURCE_BYTES,
                    "source_file_limit": source_policy.MAX_SOURCE_FILES,
                    "selection_method": (
                        "Production first, then sorted source. Priority text shares slots with CI Python. "
                        "Deferred workflows use the local workflow budget. Only verified measurements count."
                        if promoted else
                        "Bounded priority metadata and sorted exact-revision source blobs within the existing full-source file and byte budgets."
                    )},
                "tree_sha": actual_tree,
                "tree_truncated": False,
                "tree_collection_succeeded": inventory_complete,
                "public_git_fallback_used": True,
                "_ordinary_overflow_diagnostic": overflow_diagnostic,
                "_ordinary_text_selection": (promoted, deferred),
            }, ""
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, "public_git_execution_failed"


def _workflows(
    client: Any,
    repository: str,
    snapshot: dict[str, Any],
    paths: list[str],
    retained_files: dict[str, str] | None = None,
    *,
    inventory: dict | None = None,
    raw_files: dict[str, bytes] | None = None,
    local_only: bool = False,
    attempted: frozenset[str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    commit_sha = str(snapshot.get("commit_sha") or "")
    strict = local_only or attempted is not None or inventory is not None or raw_files is not None
    if strict and (not isinstance(inventory, dict) or not isinstance(raw_files, dict)):
        return {}, ["Direct workflow inventory or captured bytes were unavailable."]
    attempted = attempted or frozenset()
    workflow_paths = sorted(path for path in paths if ordinary_workflow_receipt.workflow_path(path))
    retained = retained_files or {}
    values: dict[str, str] = {}
    unavailable: list[str] = []
    if len(workflow_paths) > ordinary_workflow_receipt.MAX_WORKFLOW_FILES:
        unavailable.append("The direct workflow inventory exceeded the inspection limit.")
    for path in workflow_paths[:ordinary_workflow_receipt.MAX_WORKFLOW_FILES]:
        if inventory is not None and raw_files is not None:
            row = inventory.get(path, {})
            if (row.get("mode") not in ("100644", "100755") or row.get("type") != "blob"
                    or type(row.get("size")) is not int or not 0 <= row["size"] <= MAX_FILE_BYTES):
                unavailable.append("A workflow entry was outside the regular Git blob scope.")
                continue
            if not local_only and path not in attempted and path not in raw_files and path not in retained:
                from nico.assessment_network_budget import _snapshot_verified_file

                verified, error = _snapshot_verified_file(client, repository, path, commit_sha, row)
                if verified is not None and not error:
                    raw_files[path] = verified[0]
            raw = raw_files.get(path)
            text = (ordinary_workflow_receipt.verified_text(raw, row["sha"])
                    if raw is not None and len(raw) == row["size"] else None)
            if text is None:
                unavailable.append("A direct workflow could not be verified against its Git blob.")
            else:
                values[path] = text
            continue
        if path in retained:
            values[path] = retained[path]
            continue
        text, error = _text_file(client, repository, path, commit_sha)
        if text is None:
            unavailable.append(_safe_note(f"Captured-commit workflow {path}", error))
        else:
            values[path] = text
    if not workflow_paths and inventory is None:
        unavailable.append("No workflow files were present in the captured repository snapshot.")
    return values, unavailable


def _bounded_commits(commits: list[dict[str, Any]], captured_at: datetime) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in commits:
        commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
        author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
        date = _parse_iso(author.get("date"))
        if date and date <= captured_at:
            result.append(item)
    return result


def _bounded_pulls(pulls: list[dict[str, Any]], captured_at: datetime) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in pulls:
        updated = _parse_iso(item.get("updated_at"))
        if updated and updated <= captured_at:
            result.append(item)
    return result


def _verified_inventory(profile: dict, snapshot: dict) -> bool:
    """A successful listing alone does not establish the assessed denominator."""
    inventory = profile.get("receipt_inventory", profile.get("raw_blob_inventory"))
    if (profile.get("inventory_complete") is not True or not isinstance(inventory, dict)
            or profile.get("tree_collection_succeeded") is not True
            or profile.get("tree_truncated") is not False
            or not snapshot.get("tree_sha") or profile.get("tree_sha") != snapshot["tree_sha"]):
        return False
    # The bounded API lists submodules separately. An archive can contribute
    # observations, but cannot add to or remove from the verified Git tree.
    paths = set(profile["tree_paths"]) | {row["path"] for row in profile.get("submodule_entries") or []}
    return paths == {path for path, entry in inventory.items() if entry["type"] != "tree"}


def _measurement_files(files: dict[str, str], manifest: dict) -> dict[str, str]:
    """Exclude unverified bytes from measurement without shrinking the population."""
    from nico.snapshot_execution_inputs import raw_input_record

    members = manifest["members"] if manifest["snapshot_identity_verified"] is True else {}
    return {path: text for path, text in files.items()
            if path in members and members[path] == raw_input_record(text.encode("utf-8"))}


def _workflow_summary(workflows: dict[str, str], runs: list[dict[str, Any]], ci: dict[str, Any], snapshot_sha: str) -> dict[str, Any]:
    combined = "\n".join(workflows.values()).lower()
    jobs = ci.get("job_evidence") if isinstance(ci.get("job_evidence"), dict) else {}
    deployments = ci.get("deployment_evidence") if isinstance(ci.get("deployment_evidence"), dict) else {}
    terminal = [item for item in runs if item.get("conclusion")]
    return {
        "workflow_files": sorted(workflows),
        "workflow_file_count": len(workflows),
        "workflow_configuration_snapshot_sha": snapshot_sha,
        "workflow_run_count": len(runs),
        "successful_runs": sum(1 for item in terminal if item.get("conclusion") == "success"),
        "non_success_runs": sum(1 for item in terminal if item.get("conclusion") in {"failure", "timed_out", "cancelled", "action_required"}),
        "runs_matching_snapshot_sha": sum(1 for item in runs if str(item.get("head_sha") or "").lower() == snapshot_sha.lower()),
        "commands_detected": [command for command in WORKFLOW_COMMANDS if command in combined],
        "explicit_permissions_present": "permissions:" in combined,
        "secret_references_present": "secrets." in combined,
        "runtime_evidence_status": ci.get("status") or "unavailable",
        "configuration_controls": ci.get("configuration_controls") or {},
        "job_evidence": jobs,
        "deployment_evidence": deployments,
        "jobs_observed": int(jobs.get("jobs_observed") or 0),
        "successful_jobs": int(jobs.get("successful_jobs") or 0),
        "non_success_jobs": int(jobs.get("non_success_jobs") or 0),
        "job_success_rate": jobs.get("job_success_rate"),
        "average_job_duration_seconds": jobs.get("average_job_duration_seconds"),
        "median_job_duration_seconds": jobs.get("median_job_duration_seconds"),
        "deployments_observed": int(deployments.get("deployments_observed") or 0),
        "successful_deployments": int(deployments.get("successful_deployments") or 0),
        "non_success_deployments": int(deployments.get("non_success_deployments") or 0),
        "ci_runtime_guardrail": "Workflow configuration is bound to the captured commit. Run, job, and deployment evidence is historical operational evidence observed through capture time and may include other commits.",
    }


def _persist(bundle: dict[str, Any], store: StorageAdapter, filename: str) -> None:
    encoded = json.dumps(bundle, sort_keys=True, default=str).encode()
    store.put("evidence_items", str(bundle["evidence_id"]), {
        "evidence_id": bundle["evidence_id"], "customer_id": bundle.get("customer_id") or "default_customer",
        "project_id": bundle.get("project_id") or "default_project", "run_id": bundle.get("run_id") or "",
        "filename": filename, "content_type": "application/json", "size_bytes": len(encoded),
        "source": bundle.get("source") or "github_api_read_only", "repository": bundle.get("repository") or "",
        "evidence": bundle,
    })


def collect_snapshot_repository_evidence(
    context: dict[str, Any], snapshot: dict[str, Any], *,
    client: GitHubAssessmentClient | None = None, store: StorageAdapter | None = None,
    ordinary_coverage: OrdinaryCoverageCall | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Collect code evidence from one commit and label operational history separately."""
    with ExitStack() as stage_resources:
        return _collect_snapshot_repository_evidence(
            context, snapshot, client=client, store=store,
            ordinary_coverage=ordinary_coverage, stage_resources=stage_resources,
        )


def _collect_snapshot_repository_evidence(
    context, snapshot, *, client, store, ordinary_coverage, stage_resources,
) -> tuple[dict[str, Any], dict[str, Any]]:

    active_store = _store(store)
    run_id, repository = str(context.get("run_id") or ""), str(context.get("repository") or "")
    snapshot_id = str(snapshot.get("snapshot_id") or "")

    def check_claim():
        if ordinary_coverage is not None and not still_owns_stage(ordinary_coverage):
            raise TimeoutError("ordinary_capture_claim_expired")

    # A fresh detached claim cannot reconstruct the live observer or its
    # mailbox from a prior attempt. Isolate pre-CAS writes so even a late
    # worker cannot replace evidence referenced by the winning claim.
    scope = snapshot_id
    if ordinary_coverage is not None:
        from nico.ordinary_coverage_collector_v1 import still_owns_stage

        check_claim()
        scope = f"{snapshot_id}|{ordinary_coverage.lease.integrity}"
    evidence_id = _id("snapshot_repo", run_id, repository, scope)
    complexity_id = _id("snapshot_complexity", run_id, repository, scope)
    if ordinary_coverage is None:
        existing = active_store.get("evidence_items", evidence_id)
        existing_complexity = active_store.get("evidence_items", complexity_id)
        if isinstance(existing, dict) and isinstance(existing.get("evidence"), dict) and isinstance(existing_complexity, dict) and isinstance(existing_complexity.get("evidence"), dict):
            bundle, complexity = dict(existing["evidence"]), dict(existing_complexity["evidence"])
            bundle["idempotent_reuse"] = complexity["idempotent_reuse"] = True
            return bundle, complexity

    if not (snapshot.get("status") == "attached" and snapshot.get("run_id") == run_id and snapshot.get("repository") == repository and snapshot.get("commit_sha")):
        unavailable = {
            "status": "unavailable", "evidence_id": evidence_id, "run_id": run_id, "repository": repository,
            "customer_id": context.get("customer_id") or "default_customer", "project_id": context.get("project_id") or "default_project",
            "snapshot_id": snapshot_id, "source": "github_api_read_only",
            "unavailable_data_notes": ["Snapshot-bound repository evidence requires an attached snapshot with matching run and repository identity."],
            "idempotent_reuse": False, "human_review_required": True,
        }
        return unavailable, {**unavailable, "evidence_id": complexity_id, "source": "github_api_snapshot_bound_complexity"}

    github = _client_for_context(context, client)
    (
        provider_access_observed,
        access_mode,
        credential_used,
    ) = _provider_access_observation(github)
    if not provider_access_observed:
        unavailable = {
            "status": "unavailable",
            "evidence_id": evidence_id,
            "run_id": run_id,
            "repository": repository,
            "customer_id": context.get("customer_id") or "default_customer",
            "project_id": context.get("project_id") or "default_project",
            "snapshot_id": snapshot_id,
            "source": "github_api_read_only",
            "unavailable_data_notes": [
                "The GitHub collection client did not expose a valid safe access observation."
            ],
            "idempotent_reuse": False,
            "human_review_required": True,
        }
        return unavailable, {
            **unavailable,
            "evidence_id": complexity_id,
            "source": "github_api_snapshot_bound_complexity",
        }

    snapshot_access_observed = snapshot.get("provider_access_observed") is True
    if snapshot_access_observed and (
        snapshot.get("access_mode") != access_mode
        or snapshot.get("credential_used") is not credential_used
    ):
        unavailable = {
            "status": "unavailable",
            "evidence_id": evidence_id,
            "run_id": run_id,
            "repository": repository,
            "customer_id": context.get("customer_id") or "default_customer",
            "project_id": context.get("project_id") or "default_project",
            "snapshot_id": snapshot_id,
            "source": "github_api_read_only",
            "provider_access_binding_consistent": False,
            "unavailable_data_notes": [
                "The GitHub access mode changed after the immutable snapshot was captured."
            ],
            "idempotent_reuse": False,
            "human_review_required": True,
        }
        return unavailable, {
            **unavailable,
            "evidence_id": complexity_id,
            "source": "github_api_snapshot_bound_complexity",
        }

    captured_at = _parse_iso(snapshot.get("captured_at")) or datetime.now(timezone.utc)
    timeframe_days = max(30, min(int(context.get("timeframe_days") or DEFAULT_TIMEFRAME_DAYS), 365))
    since = captured_at - timedelta(days=timeframe_days)
    explicit_anonymous_binding = (
        str(context.get("provider_access_mode") or "").strip()
        == "anonymous_public"
        and context.get("provider_credential_used") is False
    )
    public_profile = None
    public_profile_error = ""
    stage_capture = None
    architecture = None
    stage_coverage_measurement = None
    if ordinary_coverage is not None:
        if not explicit_anonymous_binding or access_mode != "anonymous_public" or credential_used is not False:
            raise ValueError("ordinary_capture_access_mismatch")
        from nico.ordinary_coverage_collector_v1 import (
            admitted_binding, supports_analyzed_input_observer,
        )
        from nico.stage_local_snapshot_capture_v1 import capture_for_stage

        binding = admitted_binding(ordinary_coverage, context=context, snapshot=snapshot, client=github)
        if binding is None:
            raise ValueError("ordinary_capture_binding_mismatch")
        if supports_analyzed_input_observer(collect_complexity_evidence):
            stage_capture = stage_resources.enter_context(capture_for_stage(
                verify_authorized_source_stage=lambda: binding, client=github,
                existing_deadline=ordinary_coverage.existing_deadline,
            ))
            if stage_capture is not None and ordinary_coverage.allow_local_overflow is True:
                def live():
                    return (stage_capture is not None and stage_capture.has_admitted_tree()
                            and admitted_binding(ordinary_coverage, context=context, snapshot=snapshot,
                                                 client=github) == binding)

                architecture = ordinary_architecture_receipt.ArchitectureOverflow(
                    {k: snapshot[k] for k in ("run_id", "repository", "customer_id", "project_id",
                                              "snapshot_id", "commit_sha", "tree_sha")}, live,
                )
    if explicit_anonymous_binding:
        public_profile, public_profile_error = _public_git_profile(
            repository,
            str(snapshot.get("commit_sha") or "").strip().lower(),
            str(snapshot.get("tree_sha") or "").strip().lower(),
            **({"stage_capture_client": github, "architecture": architecture,
                "allow_local_coverage_overflow": ordinary_coverage.allow_local_overflow is True}
               if stage_capture is not None else {}),
        )
    check_claim()
    if public_profile is None and stage_capture is not None:
        stage_resources.close()
        stage_capture = None
    profile = public_profile or _profile(github, repository, snapshot)
    api_profile_notes = list(profile.get("unavailable") or [])
    if (
        access_mode == "anonymous_public"
        and credential_used is False
        and profile.get("tree_collection_succeeded") is not True
    ):
        if not explicit_anonymous_binding:
            public_profile, public_profile_error = _public_git_profile(
                repository,
                str(snapshot.get("commit_sha") or "").strip().lower(),
                str(snapshot.get("tree_sha") or "").strip().lower(),
            )
        if public_profile is not None:
            profile = public_profile
            profile["unavailable"] = sorted(
                {
                    *api_profile_notes,
                    *(profile.get("unavailable") or []),
                    (
                        "Required source evidence was acquired from credential-free "
                        "exact-SHA Git because GitHub API tree collection was unavailable."
                    ),
                }
            )
        else:
            profile["unavailable"] = sorted(
                {
                    *api_profile_notes,
                    "Credential-free exact-SHA Git source fallback was unavailable "
                    f"({public_profile_error}).",
                }
            )
    elif public_profile is not None:
        profile["unavailable"] = sorted(
            {
                *(profile.get("unavailable") or []),
                (
                    "Required source evidence was acquired from credential-free "
                    "exact-SHA Git to preserve the anonymous public access binding "
                    "without depending on GitHub API object-read quota."
                ),
            }
        )
    files = profile["files"]
    verified_inventory = _verified_inventory(profile, snapshot)
    # Keep provider availability separate from completeness for coverage,
    # the execution manifest and both assessment receipts.
    profile["inventory_complete"] = verified_inventory
    workflow_bytes = profile.pop("workflow_bytes", None)
    overflow_diagnostic = profile.pop("_ordinary_overflow_diagnostic", None)
    if ordinary_coverage is not None and overflow_diagnostic is None:
        overflow_diagnostic = {"status": (
            "disabled" if ordinary_coverage.allow_local_overflow is not True
            else "scope_or_collection_unavailable"
        ), "planned_coverage_frames": 0, "offered_coverage_frames": 0}
    inventory = profile.get("raw_blob_inventory")
    workflows, workflow_unavailable = _workflows(
        github,
        repository,
        snapshot,
        profile["tree_paths"],
        files, inventory=inventory, raw_files=workflow_bytes,
        attempted=frozenset(profile.get("raw_input_selected_paths") or ()),
        local_only=profile.get("public_git_fallback_used") is True,
    )
    if (inventory is not None and profile.get("inventory_complete") is True
            and not any(ordinary_workflow_receipt.workflow_path(path) for path in profile["tree_paths"])):
        workflow_unavailable.append("No workflow files were present in the captured repository snapshot.")
    check_claim()
    commits, commit_error = github.get_commits(repository, _iso(since))
    check_claim()
    pulls, pull_error = github.get_pulls(repository, since)
    check_claim()
    runs, run_error = github.get_workflow_runs(repository, _iso(since))
    check_claim()
    bounded_commits, bounded_pulls = _bounded_commits(commits, captured_at), _bounded_pulls(pulls, captured_at)
    bounded_runs = [item for item in runs if (_parse_iso(item.get("created_at")) or captured_at) <= captured_at]
    ci = collect_ci_runtime_evidence(github, repository, workflows, bounded_runs)
    check_claim()
    # Preserve the priority scan population even when a workflow moved to the
    # local receipt batch. The promoted test inputs serve Architecture and
    # measurement only. A failed deferred read must remain a visible gap.
    promoted, deferred = profile.pop("_ordinary_text_selection", ((), ()))
    signal_files = files
    if promoted:
        signal_files = {p: files[p] if p in files else workflows[p]
                        for p in sorted((files.keys() - set(promoted)) | (set(deferred) & workflows.keys()))}
    file_scan, dependencies = analyze_source_signals(signal_files), collect_dependencies(files)
    paths = profile["tree_paths"]
    source_paths = [path for path in paths if path.lower().endswith(SOURCE_SUFFIXES) and not path.startswith("tests/") and "test" not in path.rsplit("/", 1)[-1].lower()]
    notes = list(profile["unavailable"]) + workflow_unavailable + list(ci.get("unavailable_data_notes") or [])
    for label, error in (("Commit history", commit_error), ("Pull-request history", pull_error), ("Workflow-run history", run_error)):
        if error:
            notes.append(_safe_note(label, error))

    snapshot_sha = str(snapshot.get("commit_sha") or "")
    tree_sha = str(
        profile.get("tree_sha")
        or snapshot.get("tree_sha")
        or ""
    ).strip().lower()
    source_fingerprint, exact_source_locators = _exact_source_identity(
        repository,
        snapshot_sha,
        tree_sha,
        paths,
        list(files),
    )
    required_source_evidence_complete = bool(
        snapshot_sha
        and paths
        and source_fingerprint
        and exact_source_locators
        and verified_inventory
        and set(deferred) <= workflows.keys()
    )
    pagination_limitation = (
        "GitHub operational collections are bounded to one provider page; "
        "complete Link-header pagination proof was not retained."
    )
    if profile.get("tree_truncated") is True:
        notes.append(
            "The GitHub recursive source tree was truncated and was not treated "
            "as complete required source evidence."
        )
    notes.append(pagination_limitation)

    rate_limited = any(
        "rate limit" in str(value or "").casefold()
        or "429" in str(value or "").casefold()
        for value in (
            commit_error,
            pull_error,
            run_error,
            *notes,
            *(ci.get("unavailable_data_notes") or []),
        )
    )
    job_evidence = (
        ci.get("job_evidence")
        if isinstance(ci.get("job_evidence"), dict)
        else {}
    )
    deployment_evidence = (
        ci.get("deployment_evidence")
        if isinstance(ci.get("deployment_evidence"), dict)
        else {}
    )
    if not bounded_runs:
        ci_job_capability = _capability("ci_jobs", "supported_empty")
    elif job_evidence.get("status") == "complete":
        ci_job_capability = _capability("ci_jobs", "supported")
    elif job_evidence.get("status") == "partial":
        ci_job_capability = _capability(
            "ci_jobs",
            "supported_limited",
            "Some workflow-job evidence was unavailable.",
        )
    else:
        ci_job_capability = _capability(
            "ci_jobs",
            "collection_failed",
            "Workflow-job evidence could not be collected.",
        )

    deployment_status = str(deployment_evidence.get("status") or "")
    if deployment_status == "complete":
        deployment_capability = _capability("deployments", "supported")
    elif deployment_status == "partial":
        deployment_capability = _capability(
            "deployments",
            "supported_limited",
            "Some deployment status evidence was unavailable.",
        )
    elif deployment_status == "not_observed":
        deployment_capability = _capability("deployments", "supported_empty")
    else:
        deployment_capability = _capability(
            "deployments",
            "collection_failed",
            "GitHub deployment evidence could not be collected.",
        )

    environments = list(deployment_evidence.get("environments") or [])
    if deployment_status == "unavailable":
        environment_capability = _capability(
            "environments",
            "collection_failed",
            "GitHub environment evidence could not be collected.",
        )
    elif environments:
        environment_capability = _capability("environments", "supported")
    else:
        environment_capability = _capability("environments", "supported_empty")

    if profile.get("tree_collection_succeeded") is not True:
        tree_capability = _capability(
            "tree",
            "collection_failed",
            "The immutable recursive source tree could not be collected.",
        )
    elif profile.get("tree_truncated") is True:
        tree_capability = _capability(
            "tree",
            "supported_limited",
            "The provider returned a truncated recursive source tree.",
        )
    elif not verified_inventory:
        tree_capability = _capability(
            "tree", "supported_limited",
            "The complete source inventory could not be verified against the captured Git tree.",
        )
    elif paths:
        tree_capability = _capability("tree", "supported")
    else:
        tree_capability = _capability(
            "tree",
            "supported_empty",
            "The immutable repository source tree was empty.",
        )

    if files:
        blob_capability = _capability("blobs", "supported")
    elif not paths and profile.get("tree_collection_succeeded") is True:
        blob_capability = _capability("blobs", "supported_empty")
    else:
        blob_capability = _capability(
            "blobs",
            "collection_failed",
            "No retained text source object was available for assessment.",
        )

    provider_capability_states = [
        _capability("repository", "supported"),
        _collection_capability(
            "commits", bounded_commits, commit_error,
            credential_used=bool(credential_used), label="Commit history",
        ),
        _capability(
            "branches", "supported_limited",
            "Only the immutable default-branch identity was retained.",
        ),
        tree_capability,
        blob_capability,
        _capability("tags", "not_assessed"),
        _collection_capability(
            "change_requests", bounded_pulls, pull_error,
            credential_used=bool(credential_used), label="Pull-request history",
        ),
        _collection_capability(
            "ci_runs", bounded_runs, run_error,
            credential_used=bool(credential_used), label="Workflow-run history",
        ),
        ci_job_capability,
        environment_capability,
        deployment_capability,
        _capability("work_items", "not_assessed"),
        _capability("releases", "not_assessed"),
        _capability(
            "source_links",
            "supported" if exact_source_locators else "collection_failed",
            "" if exact_source_locators else "No exact-source locator was retained.",
        ),
    ]

    bundle = {
        "status": "attached", "evidence_id": evidence_id, "run_id": run_id, "repository": repository,
        "customer_id": context.get("customer_id") or "default_customer", "project_id": context.get("project_id") or "default_project",
        "source": "github_api_snapshot_bound_read_only", "authorization_scope": context.get("authorization_scope") or "repository assessment only",
        "repository_provider": "github",
        "repository_provider_instance": "github.com",
        "provider_access_observed": True,
        "provider_access_binding_consistent": True,
        "provider_access_mode": access_mode,
        "provider_credential_used": credential_used,
        "required_source_evidence_complete": required_source_evidence_complete,
        "provider_pagination_complete": False,
        "provider_rate_limit_state": {
            "limited": rate_limited,
            "reason": (
                "GitHub API rate limiting affected one or more evidence modules."
                if rate_limited
                else ""
            ),
        },
        "provider_collection_limitations": sorted(
            {str(note) for note in notes if str(note).strip()}
        ),
        "required_source_acquisition": (
            "credential_free_exact_sha_git"
            if profile.get("public_git_fallback_used") is True
            else "github_api_exact_revision"
        ),
        "provider_source_fingerprint": source_fingerprint,
        "exact_source_locators": exact_source_locators,
        "exact_source_locator_count": len(exact_source_locators),
        "assessment_snapshot_id": snapshot_id,
        "provider_capability_states": provider_capability_states,
        "timeframe_days": timeframe_days, "snapshot_id": snapshot_id, "snapshot_commit_sha": snapshot_sha,
        "snapshot_tree_sha": tree_sha, "snapshot_captured_at": snapshot.get("captured_at") or "",
        "code_evidence_scope": "File, manifest, workflow-configuration, executable code-signal, and complexity evidence is read from the exact captured commit.",
        "operational_evidence_scope": "Commit, PR, workflow-run, job, and deployment history is time-window evidence observed through capture time and is not exact-commit code evidence unless explicitly matched by SHA.",
        "repository_metadata": {"full_name": repository, "default_branch": snapshot.get("default_branch") or "", "visibility": snapshot.get("repository_visibility") or "unknown", "pushed_at": snapshot.get("repository_pushed_at") or "", "commit_sha": snapshot_sha, "tree_sha": snapshot.get("tree_sha") or ""},
        "file_evidence": {"files_profiled": len(files), "tree_paths_seen": len(paths), "sampled_paths": sorted(files)[:40], "top_level_items": sorted(profile["root_items"])[:40], "snapshot_commit_sha": snapshot_sha},
        "architecture_evidence": {"source_file_count": len(source_paths), "test_path_count": sum("test" in path.lower() for path in paths), "documentation_path_count": sum(path.lower().endswith(".md") or path.startswith("docs/") for path in paths), "deployment_manifests": sorted(path for path in paths if path.rsplit("/", 1)[-1] in DEPLOYMENT_NAMES)[:20], "top_level_directories": sorted(item for item in profile["root_items"] if "." not in item)[:30], "snapshot_commit_sha": snapshot_sha},
        "dependency_evidence": {"manifest_paths": sorted(path for path in files if path.rsplit("/", 1)[-1] in DEPENDENCY_MANIFEST_NAMES), "lockfile_paths": sorted(path for path in files if path.rsplit("/", 1)[-1] in LOCKFILE_NAMES), "dependency_entries": len(dependencies), "ecosystems": sorted({str(item.get("ecosystem") or "unknown") for item in dependencies}), "snapshot_commit_sha": snapshot_sha},
        "activity_evidence": {"status": "time_window_operational_evidence", "captured_through": _iso(captured_at), "commits_returned": len(bounded_commits), "pull_requests_returned": len(bounded_pulls), "merged_pull_requests": sum(bool(item.get("merged_at")) for item in bounded_pulls), "open_pull_requests": sum(item.get("state") == "open" for item in bounded_pulls), "sample_commits": [{"sha": str(item.get("sha") or "")[:12], "date": ((item.get("commit") or {}).get("author") or {}).get("date") or "", "message": _short((item.get("commit") or {}).get("message"), 160)} for item in bounded_commits[:10]], "sample_pull_requests": [{"number": item.get("number"), "state": item.get("state") or "unknown", "merged": bool(item.get("merged_at")), "updated_at": item.get("updated_at") or "", "title": _short(item.get("title"), 160)} for item in bounded_pulls[:10]]},
        "workflow_evidence": _workflow_summary(workflows, bounded_runs, ci, snapshot_sha),
        "code_signal_evidence": {
            "todo_fixme_security_notes": len(file_scan.get("todos") or []),
            "risk_pattern_hits": len(file_scan.get("risks") or []),
            "risk_records": list(file_scan.get("risk_records") or [])[:50],
            "excluded_non_production_risk_count": len(file_scan.get("excluded_non_production_risks") or []),
            "potential_secret_pattern_hits": len(file_scan.get("secrets") or []),
            "verified_example_placeholder_secret_count": len(file_scan.get("verified_example_placeholder_secrets") or []),
            "test_files_profiled": len(file_scan.get("test_paths") or []),
            "documentation_files_profiled": len(file_scan.get("docs") or []),
            "analysis_version": file_scan.get("analysis_version"),
            "executable_source_only": file_scan.get("executable_source_only") is True,
            "comments_and_strings_excluded": file_scan.get("comments_and_strings_excluded") is True,
            "snapshot_commit_sha": snapshot_sha,
        },
        "unavailable_data_notes": sorted({str(note) for note in notes if str(note).strip()}),
        "retention_note": "Only summarized repository evidence and bounded sampled-file analysis are retained; credentials and raw CI logs are not retained.",
        "idempotent_reuse": False, "human_review_required": True,
    }
    from nico.snapshot_execution_inputs import execution_input_manifest
    measurement_profile = {**profile, "tree_collection_succeeded": verified_inventory}
    bundle['execution_input_manifest'] = execution_input_manifest(measurement_profile, snapshot)
    reviewed_tree = profile.get("tree_sha")
    bundle["architecture_evidence"]["source_observation"] = analyze_source_architecture(
        files, run_id=run_id, repository=repository, commit_sha=snapshot_sha, snapshot_id=snapshot_id,
        reviewed_tree_sha=reviewed_tree if verified_inventory else "",
        raw_blob_inventory=(
            profile.get("reviewed_source_blob_inventory", profile.get("raw_blob_inventory"))
            if verified_inventory else None
        ),
    )
    receipt_identity = {
        **{key: bundle[key] for key in ("run_id", "repository", "customer_id", "project_id", "snapshot_id")},
        "commit_sha": snapshot_sha, "tree_sha": snapshot.get("tree_sha"),
    }
    # The bounded provider keeps links out of executable and file-read scope.
    # Include them in the receipt inventory so they cannot disappear as absent.
    receipt_profile = profile
    if "receipt_inventory" in profile:
        inventory = profile.pop("receipt_inventory")
        paths_for_receipt = sorted(set(paths) | {row["path"] for row in profile["submodule_entries"]})
        receipt_profile = {**profile, "raw_blob_inventory": inventory, "tree_paths": paths_for_receipt}
    bundle["architecture_receipt"] = ordinary_architecture_receipt.build_receipt(
        receipt_identity, receipt_profile, bundle["architecture_evidence"]["source_observation"],
        overflow=architecture if profile is public_profile else None,
    )
    if stage_capture is not None and still_owns_stage(ordinary_coverage):
        from nico.cli_facade_capture_mailbox_v1 import current_cli_facade_recorder

        record_cli = current_cli_facade_recorder()
        if record_cli is not None:
            record_cli(snapshot=snapshot, protected_profile=profile,
                       receipt=bundle["architecture_receipt"])
    application = ordinary_architecture_approval.bind_approval(
        bundle["architecture_receipt"], context.get("evidence_ledger_id"),
    )
    if application is not None:
        bundle["architecture_approval"] = application
    workflow_entries = [
        {**row, "path": path} for path, row in (inventory or {}).items()
        if ordinary_workflow_receipt.workflow_path(path) and row.get("type") != "tree"
    ]
    bundle["workflow_receipt"] = ordinary_workflow_receipt.build_receipt(
        receipt_identity, workflow_entries,
        verified_inventory and isinstance(inventory, dict)
        and {row["path"] for row in workflow_entries} == {
            path for path in receipt_profile["tree_paths"] if ordinary_workflow_receipt.workflow_path(path)
        },
        workflow_bytes,
    )
    # Scope configuration claims to the same parsed evidence as Ordinary
    # scoring. A partial capture must not fall back to lexical command hits.
    workflow_proof = bundle["workflow_receipt"]
    bundle["workflow_evidence"].update(
        configuration_controls=dict(workflow_proof["configuration_controls"]),
        explicit_permissions_present=workflow_proof["explicit_permissions_present"],
    )
    if workflow_proof["status"] in ("unavailable", "incomplete"):
        # A readable subset can show that files exist, but not that the full
        # workflow configuration matches this commit.
        bundle["workflow_evidence"]["workflow_configuration_snapshot_sha"] = None
        bundle["workflow_evidence"]["ci_runtime_guardrail"] = (
            "Workflow configuration was not fully verified at the captured commit. "
            "Runs, jobs and deployments are historical operational evidence and can include other commits."
        )
        bundle["code_evidence_scope"] = (
            "The captured commit identifies the requested revision. Workflow configuration is incomplete. "
            "Only verified source files contribute to measured coverage."
        )
        if not workflows:
            bundle["workflow_evidence"]["workflow_configuration_assessed"] = False
    if isinstance(workflow_bytes, dict):
        workflow_bytes.clear()
    # Candidate source capture belongs to the verified scanner workspace, after
    # its candidate inventory exists. Do not spend a second capture budget here.
    check_claim()
    complexity_files = _measurement_files(files, bundle["execution_input_manifest"])
    if stage_capture is None:
        measured = collect_complexity_evidence(complexity_files)
        coverage = profile_coverage(measurement_profile, measured)
    else:
        analyzed_inputs: dict[str, str] = {}

        def observe_analyzed(path, content_sha256):
            if path in analyzed_inputs:
                # An invalid duplicate must not interfere with baseline output.
                analyzed_inputs[path] = ""
            else:
                analyzed_inputs[path] = content_sha256

        measured = collect_complexity_evidence(complexity_files, record_analyzed_input=observe_analyzed)

        def same_call_python_parse(path: str, text: str) -> bool:
            digest = analyzed_inputs.get(path)
            if not digest or type(text) is not str or complexity_files.get(path) != text:
                return False
            return hashlib.sha256(text.encode("utf-8", errors="strict")).hexdigest() == digest

        # Only the trusted in-process observer from this exact analysis call
        # can avoid a second Python parse. Persisted paths never confer trust.
        coverage = profile_coverage(
            measurement_profile, measured, _same_call_python_parse=(
                same_call_python_parse
                if measured.get("analyzer_version") == "nico.typescript_ast_complexity.v1" else None
            ),
        )
    from nico.typescript_ast_complexity_v1 import PROTECTED_COMPILER_DIAGNOSTIC_KEY

    compiler_diagnostic = measured.pop(PROTECTED_COMPILER_DIAGNOSTIC_KEY, None)
    if stage_capture is not None:
        from nico.ordinary_coverage_collector_v1 import build_stage_measurement

        def stage_measured(captured_input):
            nonlocal stage_coverage_measurement
            stage_coverage_measurement = build_stage_measurement(
                ordinary_coverage, captured_input, files=complexity_files, measured=measured,
                coverage=coverage, observed_inputs=analyzed_inputs,
            )

        stage_capture.consume(stage_measured)
        analyzed_inputs.clear()
        stage_resources.close()
    bundle["file_evidence"]["profile_coverage"] = coverage
    complexity = {
        **measured, "profile_coverage": coverage, "evidence_id": complexity_id, "run_id": run_id, "repository": repository,
        "customer_id": bundle["customer_id"], "project_id": bundle["project_id"], "source": "github_api_snapshot_bound_complexity",
        "authorization_scope": bundle["authorization_scope"], "snapshot_id": snapshot_id, "snapshot_commit_sha": snapshot_sha,
        "snapshot_tree_sha": snapshot.get("tree_sha") or "", "profiled_file_count": len(files), "profile_unavailable_count": len(profile["unavailable"]),
        "idempotent_reuse": False, "human_review_required": True,
        "guardrail": "Complexity measurements cover only readable sampled source files from the exact captured commit.",
    }
    from nico.source_function_measurements_v1 import bind_measurements
    bind_measurements(complexity)
    from nico.source_function_collection_v1 import bind_collection
    bind_collection(complexity)
    if profile["unavailable"]:
        complexity["unavailable_data_notes"] = sorted(set(list(complexity.get("unavailable_data_notes") or []) + [f"{len(profile['unavailable'])} captured-commit profile item(s) were unavailable; complexity coverage is limited to readable sampled files."]))
    check_claim()
    _persist(bundle, active_store, "snapshot-repository-evidence.json")
    _persist(complexity, active_store, "snapshot-complexity-evidence.json")
    audit_details = {"run_id": run_id, "repository": repository, "snapshot_id": snapshot_id,
                     "snapshot_commit_sha": snapshot_sha, "files_profiled": len(files),
                     "workflow_files": len(workflows), "complexity_files": complexity.get("files_analyzed") or 0}
    if overflow_diagnostic is not None:
        # Audit only. Offered frames aren't admitted or measured coverage.
        audit_details["ordinary_overflow"] = overflow_diagnostic
    if compiler_diagnostic is not None:
        audit_details["ordinary_compiler"] = compiler_diagnostic
    active_store.audit("assessment.snapshot_repository_evidence_collected", audit_details,
                       customer_id=bundle["customer_id"], project_id=bundle["project_id"])
    if stage_coverage_measurement is not None and still_owns_stage(ordinary_coverage):
        ordinary_coverage.record(stage_coverage_measurement)
    return bundle, complexity
