"""Bounded, content-free evidence for ordinary GitHub workflow configuration."""

from __future__ import annotations

import hashlib
import json
import re

from nico.full_assessment_ci_evidence import workflow_configuration_controls
from nico.ordinary_workflow_controls import configuration

MAX_WORKFLOW_FILES = 90
MAX_WORKFLOW_BYTES = 240_000
MAX_TOTAL_BYTES = MAX_WORKFLOW_FILES * MAX_WORKFLOW_BYTES
_MAX_INVENTORY = 100_000
_LEGACY = "nico.ordinary-workflow-receipt.v1"
TEXT_RECEIPT = "nico.ordinary-workflow-receipt.v2"
VERSION = "nico.ordinary-workflow-receipt.v3"
_IDENTITY = {"run_id", "repository", "customer_id", "project_id", "snapshot_id", "commit_sha", "tree_sha"}
_COUNTS = ("eligible", "observed", "missing", "unsupported")
_FIELDS = {
    "identity", "version", "status", *_COUNTS, "digest", "inventory_digest", "inventory_complete",
    "configuration_controls", "explicit_permissions_present",
}
_CONTROL_KEYS = workflow_configuration_controls({}).keys() - {"control_count"}


def workflow_path(path: str) -> bool:
    return isinstance(path, str) and bool(re.fullmatch(r"\.github/workflows/[^/\x00]*\.ya?ml", path))


def _valid_identity(identity: dict) -> bool:
    if (not isinstance(identity, dict) or identity.keys() != _IDENTITY
            or not all(isinstance(v, str) and v.strip() and len(v) <= 512 for v in identity.values())):
        return False
    return (len(identity["commit_sha"]) == len(identity["tree_sha"])
            and all(re.fullmatch(r"[0-9a-f]{40}", identity[k]) and identity[k].strip("0") for k in ("commit_sha", "tree_sha")))


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verified_text(raw: bytes, oid: str) -> str | None:
    if not isinstance(raw, bytes) or len(raw) > MAX_WORKFLOW_BYTES:
        return None
    blob = b"blob " + str(len(raw)).encode() + b"\0" + raw
    if hashlib.sha1(blob, usedforsecurity=False).hexdigest() != oid:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if "\x00" in text or text.lstrip().startswith(("version https://git-lfs.github.com/", "version https://hawser.github.com/")):
        return None
    return text


def build_receipt(identity: dict, entries: list[dict], complete: bool, raw_files: dict[str, bytes]) -> dict:
    """Callers must prove tree completeness independently of file selection."""
    bound = _valid_identity(identity)
    exhaustive = bound and complete is True
    if not isinstance(entries, list) or len(entries) > _MAX_INVENTORY:
        entries = []
        exhaustive = False
    if not isinstance(raw_files, dict):
        raw_files = {}
        exhaustive = False

    inventory = {}
    for entry in entries:
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path or "\x00" in path:
            exhaustive = False
        elif workflow_path(path):
            # Duplicate paths cannot establish a unique blob even if the IDs agree.
            inventory[path] = entry if path not in inventory else {}
    if any(workflow_path(p) and p not in inventory for p in raw_files):
        exhaustive = False

    observed = 0
    found = set()
    manifest = []
    unsupported = total = 0
    for index, path in enumerate(sorted(inventory)):
        row = inventory[path]
        mode, oid, size = row.get("mode"), row.get("sha"), row.get("size")
        if (not bound or row.get("type") != "blob" or mode not in ("100644", "100755")
                or type(size) is not int or not 0 <= size <= MAX_WORKFLOW_BYTES
                or not isinstance(oid, str) or len(oid) != len(identity["tree_sha"])
                or not oid.strip("0") or not re.fullmatch(r"[0-9a-f]+", oid)):
            unsupported += 1
            manifest.append((path, "unsupported"))
            continue
        manifest.append((path, mode, oid, size))
        raw = raw_files.get(path)
        if index >= MAX_WORKFLOW_FILES or total + size > MAX_TOTAL_BYTES or raw is None:
            continue
        total += size
        text = verified_text(raw, oid) if isinstance(raw, bytes) and len(raw) == size else None
        controls = configuration(text) if text is not None else None
        if controls is None:
            unsupported += 1
        else:
            observed += 1
            found.update(controls)

    eligible = len(inventory)
    if not eligible:
        status = "empty" if exhaustive else "unavailable"
    else:
        status = "verified" if exhaustive and observed == eligible else "incomplete"
    verified = status == "verified"
    receipt = {
        "version": VERSION,
        "identity": dict(identity) if bound else {},
        "status": status,
        "eligible": eligible,
        "observed": observed,
        "missing": eligible - observed - unsupported,
        "unsupported": unsupported,
        "inventory_digest": _digest(manifest),
        "inventory_complete": exhaustive,
        "configuration_controls": {
            **{key: key in found for key in sorted(_CONTROL_KEYS)},
            "control_count": len(found & _CONTROL_KEYS),
        } if verified else {},
        "explicit_permissions_present": ("permissions" in found) if verified else None,
    }
    return {**receipt, "digest": _digest(receipt)}


def valid_controls(controls: object) -> bool:
    return (isinstance(controls, dict) and controls.keys() == _CONTROL_KEYS | {"control_count"}
            and all(type(controls[k]) is bool for k in _CONTROL_KEYS)
            and type(controls["control_count"]) is int
            and controls["control_count"] == sum(controls[k] for k in _CONTROL_KEYS))


def valid_receipt(receipt: object, identity: dict) -> bool:
    """Check integrity and binding. Only status 'verified' carries measurements."""
    if (not isinstance(receipt, dict) or receipt.keys() != _FIELDS
            or receipt["version"] not in (_LEGACY, TEXT_RECEIPT, VERSION)
            or not _valid_identity(identity) or receipt["identity"] != identity):
        return False
    if any(type(receipt[k]) is not int or not 0 <= receipt[k] <= _MAX_INVENTORY for k in _COUNTS):
        return False
    eligible, observed, missing, unsupported = (receipt[k] for k in _COUNTS)
    if observed > MAX_WORKFLOW_FILES or eligible != observed + missing + unsupported:
        return False
    inventory_digest = receipt["inventory_digest"]
    if (not isinstance(inventory_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", inventory_digest)
            or not inventory_digest.strip("0")
            or (inventory_digest == _digest([])) != (eligible == 0)):
        return False
    status = receipt["status"]
    complete = receipt["inventory_complete"]
    if type(complete) is not bool:
        return False
    if eligible:
        expected = "verified" if complete and observed == eligible else "incomplete"
    else:
        expected = "empty" if complete else "unavailable"
    if status != expected:
        return False
    controls = receipt["configuration_controls"]
    permissions = receipt["explicit_permissions_present"]
    if status == "verified":
        if observed != eligible or type(permissions) is not bool or not valid_controls(controls):
            return False
    elif controls != {} or permissions is not None:
        return False
    return receipt["digest"] == _digest({k: v for k, v in receipt.items() if k != "digest"})
