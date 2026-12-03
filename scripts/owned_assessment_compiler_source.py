"""Protected source-only join; does not construct or launch a compiler."""
from collections.abc import Mapping
from hashlib import sha1, sha256
from hmac import compare_digest
import json

from nico.snapshot_execution_inputs import accepted_owned_web_projection

_WEB = "apps/web/"
_DOCUMENTATION = _WEB + ".env.example"
_DOCUMENTATION_ID = {"oid": "f86e8dc54b982603849735f738e5e673f9cb794e", "mode": "100644", "size": 146}
_LIMIT = 20 * 1024**2


def bind_assessment_compiler_source(*, retained_manifest, source_inventory, source_mount,
                                    expected_source_mount_sha256):
    """Verify actual accepted metadata against exactly the compiler source mount."""
    projected = accepted_owned_web_projection(retained_manifest)
    accepted = projected["paths"]
    if (not isinstance(source_inventory, Mapping) or not isinstance(source_mount, Mapping)
            or not isinstance(expected_source_mount_sha256, str)
            or accepted.get(_DOCUMENTATION) != _DOCUMENTATION_ID):
        raise ValueError("owned_compiler_source_projection_unverified")
    expected = set(accepted) - {_DOCUMENTATION}
    if set(source_inventory) != expected or set(source_mount) != {p[len(_WEB):] for p in expected}:
        raise ValueError("owned_compiler_source_projection_population")
    rows, total = [], 0
    for relative in sorted(source_mount):
        data = source_mount[relative]
        full = _WEB + relative
        meta = accepted[full]
        if type(data) is not bytes or len(data) != meta["size"]:
            raise ValueError("owned_compiler_source_projection_content")
        total += len(data)
        if total > _LIMIT:
            raise ValueError("owned_compiler_source_projection_budget")
        digest = sha256(data).hexdigest()
        pinned = source_inventory[full]
        if (not isinstance(pinned, str) or not compare_digest(digest, pinned)
                or not compare_digest(sha1(f"blob {len(data)}\0".encode() + data,
                                           usedforsecurity=False).hexdigest(), meta["oid"])):
            raise ValueError("owned_compiler_source_projection_content")
        rows.append([relative, digest])
    mount_digest = sha256(json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    if not compare_digest(mount_digest, expected_source_mount_sha256):
        raise ValueError("owned_compiler_source_projection_mount")
    return {"assessment_manifest_sha256": retained_manifest["manifest_sha256"],
            "compiler_source_mount_sha256": mount_digest,
            "assessment_web_count": len(accepted), "compiler_web_count": len(rows)}
