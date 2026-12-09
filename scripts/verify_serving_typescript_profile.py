"""Operator-only readback of the exact protected build's private TypeScript profile.

Invoke after protected CI. A checkout uses the current Git verification path.
For a Git-free serving image, opt in to --serving-image and provide a JSON
object with selection and sorted paths from the same commit's Git tree. Paths
cover apps/web and the four TARGET_PROVENANCE files; they are not trusted until
the actual image bytes reproduce the protected CI commitment. Check serving
revision separately. This is not an assessment, authorization, or delivery proof.
"""
import argparse
import json
from pathlib import Path
import sys

from nico import nico_current_typescript_inputs_v1 as proof
from nico import nico_current_typescript_v1 as current
from nico import nico_owned_typescript_install_v1 as install
from nico.nico_ci_typescript_evidence_v1 import _json


_MAX_SELECTOR_BYTES = 4096
_MAX_IMAGE_REQUEST_BYTES = 16 * 1024 * 1024


def _image_sources(root, paths):
    """Read a caller-supplied path list; the protected commitment authenticates its digest."""
    proof.require(isinstance(paths, list)
                  and len(proof.TARGET_PROVENANCE) < len(paths) <= proof.MAX_FILES
                  and all(proof.safe_path(path) for path in paths)
                  and paths == sorted(set(paths))
                  and set(proof.TARGET_PROVENANCE) <= set(paths),
                  "typescript_serving_inventory")
    web, inventory, remaining = {}, {}, proof.MAX_BYTES
    for path in paths:
        proof.require(path.startswith(proof.WEB) or path in proof.TARGET_PROVENANCE,
                      "typescript_serving_inventory_scope")
        raw = proof.read_file(root, path, min(remaining, proof.MAX_FILE))
        remaining -= len(raw)
        inventory[path] = proof.digest(raw)
        if path.startswith(proof.WEB):
            web[path] = raw
    proof.require(web, "typescript_serving_inventory_empty")
    return web, inventory


def verify(checkout, selection, *, image_paths=None):
    commit, tree = selection["target_commit"], selection["target_tree"]
    current._selector(selection, {"commit_sha": commit, "tree_sha": tree})
    proof.require((selection["producer_commit"], selection["producer_tree"]) == (commit, tree),
                  "typescript_same_protected_revision_required")
    expected = current._authenticated(selection)
    if image_paths is None:
        source, inventory = proof.assessed_sources(checkout, commit, tree)
    else:
        source, inventory = _image_sources(checkout, image_paths)
    inventory_hash = proof.fingerprint(inventory)
    proof.verify_ordinary_inventory(commit, tree, inventory_hash)
    web_hash = proof.fingerprint({p: h for p, h in inventory.items() if p.startswith(proof.WEB)})
    profile = install.ROOT / "profiles" / web_hash
    manifest = _json(proof.read_file(profile, "manifest.json", 2 << 20))
    proof.require(isinstance(manifest, dict) and set(manifest) == {"inputs", "material"},
                  "typescript_private_profile_structure")
    inputs, material = manifest["inputs"], manifest["material"]
    current._inputs(inputs)
    proof.require(inputs["web_inventory_sha256"] == web_hash
                  and inputs["configuration_sha256"] == inventory[proof.WEB + "tsconfig.json"]
                  and inputs["lockfile_sha256"] == inventory[proof.WEB + "package-lock.json"]
                  and isinstance(material, dict) and 0 < len(material) <= proof.MAX_FILES
                  and proof.fingerprint(material) == inputs["material_sha256"]
                  and all(material.get(p) == h for p, h in inputs["generated"].items()),
                  "typescript_private_profile_population")
    observed = proof.producer_commitment(commit, tree, inputs, commit, tree, inventory_hash)
    proof.require(observed == expected, "typescript_protected_image_commitment_mismatch")
    # Match the requester's combined source and profile material budget.
    remaining = proof.MAX_BYTES - sum(map(len, source.values()))
    for path, digest in material.items():
        proof.require(proof.is_sha(digest, 64) and (path in inputs["generated"] or path.startswith(proof.DEPS)
                      or (path.startswith(proof.LIB) and path.endswith(".d.ts"))
                      or (path == proof.COMPILER_PACKAGE and digest == inputs["compiler_package_sha256"]
                          and commit != current.sealer.HISTORICAL_COMMIT)),
                      "typescript_private_profile_member")
        raw = proof.read_file(profile, path, min(proof.MAX_FILE, remaining))
        proof.require(proof.digest(raw) == digest, "typescript_private_profile_member_digest")
        remaining -= len(raw)
    return {"commit_sha": commit, "tree_sha": tree, "producer_run": selection["run_id"],
            "producer_job": selection["job_id"], "producer_attempt": selection["run_attempt"],
            "source_verification": "exact_git_checkout" if image_paths is None else "protected_image_inventory",
            "private_profile_matches_protected_commitment": True, "assessment_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--serving-image", action="store_true",
                        help="read a selector and exact Git-tree path list from stdin")
    args = parser.parse_args()
    try:
        limit = _MAX_IMAGE_REQUEST_BYTES if args.serving_image else _MAX_SELECTOR_BYTES
        raw = sys.stdin.buffer.read(limit + 1)
        proof.require(len(raw) <= limit, "typescript_selection_size")
        request = _json(raw)
        root = args.checkout.resolve(strict=True)
        if args.serving_image:
            proof.require(isinstance(request, dict) and set(request) == {"selection", "paths"}
                          and isinstance(request["paths"], list), "typescript_serving_request")
            result = verify(root, request["selection"], image_paths=request["paths"])
        else:
            result = verify(root, request)
        print(json.dumps(result, sort_keys=True))
    except Exception:
        print("Serving TypeScript profile did not verify.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
