"""Project verified owned native controls without releasing their bodies or Docker metadata."""
import json
import os
import re
from pathlib import Path

from nico.ci_audit_receipt import component, workflow_identity
from scripts.export_qualified_cpp_worker_image import validate_control_proof

FILES = ("cppcheck-worker-control.json", "cppcheck-build-toolchain.txt", "cppcheck-build-resources.txt",
         "cppcheck-tool-bytes.sha256", "cppcheck-sanitizer-runtime.sha256", "cppcheck-image-id.txt",
         "cppcheck-image-metadata.json")


def build(root, identity):
    image = (root / "cppcheck-image-id.txt").read_text().strip()
    metadata = json.loads((root / "cppcheck-image-metadata.json").read_bytes())
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", image) or len(metadata) != 1
            or metadata[0].get("Id") != image or metadata[0].get("Architecture") != "amd64"
            or metadata[0].get("Os") != "linux"):
        raise ValueError("native image identity mismatch")
    proof = json.loads((root / "cppcheck-worker-control.json").read_bytes())
    digest, profiles = validate_control_proof(proof, source_sha=identity["commit"], image=image)
    for filename, rows in (("cppcheck-tool-bytes.sha256", 3), ("cppcheck-sanitizer-runtime.sha256", 2)):
        lines = (root / filename).read_text().splitlines()
        if len(lines) != rows or not all(re.fullmatch(r"[0-9a-f]{64}  /[^\r\n]+", line) for line in lines):
            raise ValueError("invalid native tool or runtime digest manifest")
    return {"schema": "nico.cppcheck_native_control_receipt.v1", "identity": identity,
            "image": image, "qualified_profiles": profiles, "evidence_sha256": digest,
            "components": {name: component(root / name) for name in FILES}}


if __name__ == "__main__":
    result = build(Path("."), workflow_identity(os.environ["GITHUB_SHA"]))
    Path("cppcheck-native-control-receipt.json").write_text(json.dumps(result, sort_keys=True) + "\n")
