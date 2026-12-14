"""Stage already-verified handoff files for a future authorized publisher."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import zipfile

LIMITS = {"handoff.json": 65536, "qualification.json": 4 * 1024 * 1024}
FIXED_SCOPE = {
    "source_sha": "5c47a0851ee7377c03541851f70f0853e9995587",
    "archive_sha256": "316e613ea8237395e0d56fb0c128571ecda7b461f9f0f2145642fcf431b62b54",
    "handoff_sha256": "bcdc27bae88994b1d36a9b8b34034018dbfa8f0cdb532684289876e080411101",
    "tar_sha256": "b170c87f2dc0cd2d0ed8b53890355d4f1f41ce2f00f2213d326b104a7c81b700",
    "image_config_id": "sha256:380b9fd38574a7a0417837c492c9ba55baa4751d814e821a26c52a61ec6fa6e9",
}


def stage(zip_path, proof_path, destination):
    proof = json.loads(proof_path.read_text(encoding="utf-8"))
    if (
        proof.get("schema") != "nico.retained-worker-image-preflight.v1"
        or any(proof.get(key) != value for key, value in FIXED_SCOPE.items())
        or proof.get("registry_published") is not False
        or proof.get("production_qualified") is not False
    ):
        raise ValueError("promotion_stage_invalid_preflight")
    with zip_path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != FIXED_SCOPE["archive_sha256"]:
            raise ValueError("promotion_stage_archive_mismatch")
        source.seek(0)
        with zipfile.ZipFile(source) as zipped:
            expected = {"image.tar", *LIMITS}
            if len(zipped.infolist()) != len(expected) or set(zipped.namelist()) != expected:
                raise ValueError("promotion_stage_unexpected_members")
            if any(not 0 < zipped.getinfo(member).file_size <= limit for member, limit in LIMITS.items()):
                raise ValueError("promotion_stage_unexpected_metadata_size")
            handoff_bytes = zipped.read("handoff.json")
            if hashlib.sha256(handoff_bytes).hexdigest() != FIXED_SCOPE["handoff_sha256"]:
                raise ValueError("promotion_stage_handoff_mismatch")
            meta = json.loads(handoff_bytes)
            tar_meta = meta["archive"]
            if (
                tar_meta["sha256"] != FIXED_SCOPE["tar_sha256"]
                or tar_meta["bytes"] != 1479869440
                or zipped.getinfo("image.tar").file_size != tar_meta["bytes"]
            ):
                raise ValueError("promotion_stage_unexpected_tar")
            destination.mkdir(mode=0o700)
            try:
                for member in sorted(expected):
                    digest = hashlib.sha256()
                    total = 0
                    with zipped.open(member) as reader, (destination / member).open("xb") as writer:
                        while block := reader.read(1024 * 1024):
                            total += len(block)
                            if total > zipped.getinfo(member).file_size:
                                raise ValueError("promotion_stage_oversize")
                            digest.update(block)
                            writer.write(block)
                    if total != zipped.getinfo(member).file_size:
                        raise ValueError("promotion_stage_incomplete")
                    if member == "image.tar" and digest.hexdigest() != FIXED_SCOPE["tar_sha256"]:
                        raise ValueError("promotion_stage_tar_mismatch")
                (destination / "ready-for-authorized-publisher.json").write_text(json.dumps({
                    **FIXED_SCOPE, "source_run_id": 49180871522, "source_artifact_id": 16704027155,
                    "staged": True, "publication_authorized": False, "production_qualified": False,
                }, sort_keys=True) + "\n", encoding="utf-8")
            except BaseException:
                shutil.rmtree(destination)
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("zip_path", "proof_path", "destination"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    stage(**vars(args))
