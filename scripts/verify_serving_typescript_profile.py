"""Operator-only readback of the exact protected build's private TypeScript profile.

Invoke in the serving image with an authorized checkout after protected CI.
This checks build inputs, not an assessment, requester authorization, or delivery.
"""
import argparse
import json
from pathlib import Path
import sys

from nico import nico_current_typescript_inputs_v1 as proof
from nico import nico_current_typescript_v1 as current
from nico import nico_owned_typescript_install_v1 as install
from nico.nico_ci_typescript_evidence_v1 import _json


def verify(checkout, selection):
    commit, tree = selection["target_commit"], selection["target_tree"]
    current._selector(selection, {"commit_sha": commit, "tree_sha": tree})
    proof.require((selection["producer_commit"], selection["producer_tree"]) == (commit, tree),
                  "typescript_same_protected_revision_required")
    source, inventory = proof.assessed_sources(checkout, commit, tree)
    inventory_hash = proof.fingerprint(inventory)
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
    expected = current._authenticated(selection)
    observed = proof.producer_commitment(commit, tree, inputs, commit, tree, inventory_hash)
    proof.require(observed == expected, "typescript_protected_image_commitment_mismatch")
    # Match the requester's combined source and profile material budget.
    remaining = proof.MAX_BYTES - sum(map(len, source.values()))
    for path, digest in material.items():
        proof.require(proof.is_sha(digest, 64) and (path in inputs["generated"] or path.startswith(proof.DEPS)
                      or (path.startswith(proof.LIB) and path.endswith(".d.ts"))),
                      "typescript_private_profile_member")
        raw = proof.read_file(profile, path, min(proof.MAX_FILE, remaining))
        proof.require(proof.digest(raw) == digest, "typescript_private_profile_member_digest")
        remaining -= len(raw)
    return {"commit_sha": commit, "tree_sha": tree, "producer_run": selection["run_id"],
            "producer_job": selection["job_id"], "producer_attempt": selection["run_attempt"],
            "private_profile_matches_protected_commitment": True, "assessment_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(4097)
        proof.require(len(raw) <= 4096, "typescript_selection_size")
        print(json.dumps(verify(args.checkout.resolve(strict=True), _json(raw)), sort_keys=True))
    except Exception:
        print("Serving TypeScript profile did not verify.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
