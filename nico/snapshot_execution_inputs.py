"""Original-byte acquisition identities, distinct from decoded report text.

This manifest does not choose a build configuration, execution budget or image.
Only a later qualified internal contract can select its required population.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re


def raw_input_record(raw: bytes) -> dict:
    return {'blob_sha': hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw,
                                    usedforsecurity=False).hexdigest(),
            'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def matches_tree(record: dict, entry: dict) -> bool:
    return (entry.get('type') == 'blob' and entry.get('mode') in {'100644', '100755'}
            and record['blob_sha'] == entry.get('sha')
            and type(entry.get('size')) is int and record['bytes'] == entry['size'])


def _manifest_digest(fields: dict) -> str:
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def verified_inventory_paths(manifest, commit, tree):
    """Return the retained inventory only when its source and contents are bound."""
    if (not isinstance(manifest, dict) or manifest.get("schema") != "nico.snapshot-execution-inputs.v1"
            or manifest.get("snapshot_identity_verified") is not True or manifest.get("inventory_complete") is not True
            or not re.fullmatch(r"[0-9a-f]{40}", str(commit)) or manifest.get("snapshot_commit_sha") != commit
            or not re.fullmatch(r"[0-9a-f]{40}", str(tree)) or manifest.get("snapshot_tree_sha") != tree):
        return None
    paths = manifest.get("inventory_paths")
    if (not isinstance(paths, list) or not all(isinstance(path, str) and path for path in paths)
            or paths != sorted(set(paths))):
        return None
    try:
        digest = _manifest_digest({k: v for k, v in manifest.items() if k != "manifest_sha256"})
    except (TypeError, ValueError):
        return None
    return paths if manifest.get("manifest_sha256") == digest else None


_OWNED_WEB_PIN = ("faaa10b037eb58e4175561b96dadf0d929764df4",
                  "2b34a0dcd034e872c21142b4c742b63e80c08714")


def _owned_web_records(paths, inventory):
    """Project exact tree metadata only; never read source or environment bytes."""
    selected = [path for path in paths if path.startswith("apps/web/")]
    if not isinstance(inventory, dict) or len(selected) != 201:
        return None
    records = {}
    for path in selected:
        row = inventory.get(path)
        if (not isinstance(row, dict) or row.get("type") != "blob"
                or row.get("mode") not in {"100644", "100755"}
                or not re.fullmatch(r"[0-9a-f]{40}", str(row.get("sha")))
                or type(row.get("size")) is not int or not 0 <= row["size"] <= 4 * 1024**2):
            return None
        records[path] = {"oid": row["sha"], "mode": row["mode"], "size": row["size"]}
    return records


def accepted_owned_web_projection(manifest):
    """Adapt a verified retained assessment manifest, not a replacement Git walk."""
    commit, tree = _OWNED_WEB_PIN
    paths = verified_inventory_paths(manifest, commit, tree)
    if paths is None:
        raise ValueError("owned_web_accepted_inventory_missing")
    retained = manifest.get("owned_web_tree_records")
    if not isinstance(retained, dict):
        raise ValueError("owned_web_accepted_inventory_missing")
    if (set(retained) != {path for path in paths if path.startswith("apps/web/")}
            or len(retained) != 201):
        raise ValueError("owned_web_accepted_inventory_incomplete")
    for row in retained.values():
        if (not isinstance(row, dict) or set(row) != {"oid", "mode", "size"}
                or not re.fullmatch(r"[0-9a-f]{40}", str(row["oid"]))
                or row["mode"] not in {"100644", "100755"} or type(row["size"]) is not int
                or not 0 <= row["size"] <= 4 * 1024**2):
            raise ValueError("owned_web_accepted_inventory_invalid")
    return {"commit": commit, "tree": tree, "paths": deepcopy(retained)}


def execution_input_manifest(profile: dict, snapshot: dict) -> dict:
    """Freeze acquired member identities without promoting missing raw bytes."""
    selected = sorted(set(profile.get('raw_input_selected_paths') or []) | set(profile.get('files') or {}))
    records = profile.get('raw_input_records') or {}
    excluded = (set(profile.get('symlink_paths_not_followed') or [])
        | {row['path'] for row in profile.get('submodule_entries') or []}
        | {row['path'] for row in profile.get('lfs_pointer_entries') or []})
    members = {path: deepcopy(records[path]) for path in selected if path in records and path not in excluded}
    commit, tree = snapshot.get('commit_sha', ''), snapshot.get('tree_sha', '')
    identity_verified = (isinstance(commit, str) and re.fullmatch(r'[0-9a-f]{40}', commit) is not None
        and isinstance(tree, str) and re.fullmatch(r'[0-9a-f]{40}', tree) is not None
        and tree == profile.get('tree_sha'))
    inventory_complete = (profile.get('tree_collection_succeeded') is True
                          and profile.get('tree_truncated') is not True)
    missing = sorted(set(selected) - set(members))
    result = {'schema': 'nico.snapshot-execution-inputs.v1',
        'snapshot_commit_sha': commit, 'snapshot_tree_sha': tree,
        'snapshot_identity_verified': identity_verified, 'inventory_complete': inventory_complete,
        'inventory_paths': sorted(set(profile.get('tree_paths') or [])),
        'selected_paths': selected, 'members': members, 'unverified_paths': missing,
        'excluded_paths': sorted(excluded), 'selected_bytes': sum(row['bytes'] for row in members.values()),
        'selected_population_verified': bool(selected and identity_verified and inventory_complete and not missing
                                             and set(selected) <= set(profile.get('tree_paths') or [])),
        'assessment_contract_selected': False,
        'scope': 'Acquisition identities for selected report inputs; no execution or whole-repository assessment claim.'}
    if identity_verified and inventory_complete and (commit, tree) == _OWNED_WEB_PIN:
        web_records = _owned_web_records(result["inventory_paths"], profile.get("raw_blob_inventory"))
        if web_records is not None:
            result["owned_web_tree_records"] = web_records
    result['manifest_sha256'] = _manifest_digest(result)
    return result
