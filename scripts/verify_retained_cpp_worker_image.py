"""Verify a reviewed owned-control archive without registry or Docker access."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import zipfile

from scripts.export_qualified_cpp_worker_image import (
    MAX_ARCHIVE_BYTES,
    _canonical,
    _verify_archive_config,
    validate_control_proof,
)

SMALL_LIMITS = {"handoff.json": 65536, "qualification.json": 4 * 1024 * 1024}


def verify(archive, recipe, *, expected_zip, expected_handoff, expected_source, expected_image):
    if (
        not all(re.fullmatch(r"[a-f0-9]{64}", digest) for digest in (expected_zip, expected_handoff))
        or not re.fullmatch(r"[a-f0-9]{40}", expected_source)
        or not re.fullmatch(r"sha256:[a-f0-9]{64}", expected_image)
    ):
        raise ValueError("image_preflight_invalid_reviewed_identity")
    recipe = Path(recipe)
    with recipe.open("rb") as f:
        recipe_bytes = f.read(65537)
    if not 0 < len(recipe_bytes) <= 65536:
        raise ValueError("image_preflight_invalid_recipe")
    with Path(archive).open("rb") as f, tempfile.TemporaryDirectory(prefix="nico-image-preflight-") as temp:
        if not 0 < f.seek(0, 2) <= MAX_ARCHIVE_BYTES + 8 * 1024 * 1024:
            raise ValueError("image_preflight_zip_size")
        f.seek(0)
        outer = hashlib.file_digest(f, "sha256").hexdigest()
        if outer != expected_zip:
            raise ValueError("image_preflight_zip_mismatch")
        f.seek(0)
        with zipfile.ZipFile(f) as z:
            entries = z.infolist()
            if len(entries) != 3 or set(z.namelist()) != {"image.tar", *SMALL_LIMITS}:
                raise ValueError("image_preflight_zip_members")
            for name, limit in SMALL_LIMITS.items():
                if not 0 < z.getinfo(name).file_size <= limit:
                    raise ValueError("image_preflight_metadata_size")
            raw = z.read("handoff.json")
            handoff = json.loads(raw)
            if (
                not isinstance(handoff, dict)
                or raw != _canonical(handoff) + b"\n"
                or hashlib.sha256(raw).hexdigest() != expected_handoff
                or handoff.get("schema") != "nico.qualified-image-handoff.v1"
                or handoff.get("source_sha") != expected_source
                or handoff.get("image_config_id") != expected_image
                or handoff.get("platform") != "linux/amd64"
                or handoff.get("registry_published") is not False
                or handoff.get("production_qualified") is not False
                or handoff.get("full_project_qualification_sha256") is not None
                or handoff.get("recipe_sha256") != hashlib.sha256(recipe_bytes).hexdigest()
            ):
                raise ValueError("image_preflight_handoff_mismatch")
            proof = json.loads(z.read("qualification.json"))
            if not isinstance(proof, dict):
                raise ValueError("image_preflight_proof_type")
            proof_hash, profiles = validate_control_proof(proof, source_sha=expected_source, image=expected_image)
            if proof_hash != handoff.get("qualification_sha256") or profiles != handoff.get("owned_control_profiles"):
                raise ValueError("image_preflight_owned_proof_mismatch")
            tar = handoff.get("archive")
            if (
                not isinstance(tar, dict)
                or tar.get("name") != "image.tar"
                or type(tar.get("bytes")) is not int
                or not 0 < tar["bytes"] <= MAX_ARCHIVE_BYTES
                or tar["bytes"] != z.getinfo("image.tar").file_size
                or not isinstance(tar.get("sha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", tar["sha256"])
            ):
                raise ValueError("image_preflight_tar_shape")
            path = Path(temp) / "image.tar"
            digest = hashlib.sha256()
            count = 0
            with z.open("image.tar") as source, path.open("xb") as copy:
                while chunk := source.read(1024 * 1024):
                    count += len(chunk)
                    if count > tar["bytes"]:
                        raise ValueError("image_preflight_tar_size")
                    digest.update(chunk)
                    copy.write(chunk)
            if count != tar["bytes"] or digest.hexdigest() != tar["sha256"]:
                raise ValueError("image_preflight_tar_mismatch")
            _verify_archive_config(path, expected_image)
    return {
        "schema": "nico.retained-worker-image-preflight.v1",
        "source_sha": expected_source, "archive_sha256": outer,
        "handoff_sha256": expected_handoff, "tar_sha256": digest.hexdigest(),
        "image_config_id": expected_image, "owned_control_profiles": profiles,
        "registry_published": False, "production_qualified": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("recipe", type=Path)
    for name in ("expected-zip", "expected-handoff", "expected-source", "expected-image"):
        p.add_argument("--" + name, required=True)
    args = p.parse_args()
    print(json.dumps(verify(**vars(args)), sort_keys=True))


if __name__ == "__main__":
    main()
