"""Project verified owned native controls without releasing their bodies or Docker metadata."""
from hashlib import sha256
import json
import os
import re
import subprocess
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


def check_original_build_resources(raw, *, authenticated, expected):
    """Check already authenticated original evidence before any image reuse.

    Both mappings must come from trusted orchestration, not the artifact,
    PR input, or pull job. This does not authenticate a mapping or qualify
    the image; the normal exact-head boundary controls are still required.
    """
    scope = {
        "candidate_sha": r"[0-9a-f]{40}",
        "candidate_tree": r"[0-9a-f]{40}",
        "workflow_blob_sha": r"[0-9a-f]{40}",
        "tool_source_sha": r"[0-9a-f]{40}",
        "tool_source_tree": r"[0-9a-f]{40}",
        "recipe_sha256": r"[0-9a-f]{64}",
        "image_manifest_digest": r"sha256:[0-9a-f]{64}",
        "image_config_digest": r"sha256:[0-9a-f]{64}",
    }
    fixed = {"repository": "BoneManTGRM/NICO",
             "workflow": ".github/workflows/cpp-worker-boundary-qualification.yml",
             "kind": "original_timed_worker_boundary_build", "build_exit_code": 0}
    ids = ("run_id", "run_attempt", "job_id")
    keys = set(scope) | set(fixed) | set(ids)
    if (type(raw) is not bytes or not 0 < len(raw) <= 65_536
            or type(expected) is not dict or set(expected) != keys
            or type(authenticated) is not dict or set(authenticated) != keys | {"resource"}
            or any(type(expected[k]) is not str or not re.fullmatch(rule, expected[k])
                   for k, rule in scope.items())
            or any(type(expected[k]) is not int or expected[k] <= 0 for k in ids)
            or any(type(expected[k]) is not type(v) or expected[k] != v for k, v in fixed.items())
            or any(type(authenticated[k]) is not type(expected[k]) or authenticated[k] != expected[k]
                   for k in keys)):
        raise ValueError("native original build provenance mismatch")
    result = {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}
    record = authenticated["resource"]
    if type(record) is not dict or type(record.get("bytes")) is not int or record != result:
        raise ValueError("native original build resource mismatch")
    return result


# GNU time -v in the C locale. Accept only the fixed build command and numeric
# observations. A reader can reconstruct the original bytes in this order.
BUILD_COMMAND = ("timeout 240s docker build --network=none --iidfile cppcheck-image-id.txt "
                 "-f docker/assessment-cppcheck.Dockerfile toolchain/cppcheck")
TIME_FIELDS = (
    "User time (seconds)", "System time (seconds)", "Percent of CPU this job got",
    "Elapsed (wall clock) time (h:mm:ss or m:ss)", "Average shared text size (kbytes)",
    "Average unshared data size (kbytes)", "Average stack size (kbytes)",
    "Average total size (kbytes)", "Maximum resident set size (kbytes)",
    "Average resident set size (kbytes)", "Major (requiring I/O) page faults",
    "Minor (reclaiming a frame) page faults", "Voluntary context switches",
    "Involuntary context switches", "Swaps", "File system inputs", "File system outputs",
    "Socket messages sent", "Socket messages received", "Signals delivered", "Page size (bytes)",
    "Exit status",
)


def original_build_observation(root, component_record):
    with (root / "cppcheck-build-resources.txt").open("rb") as source:
        raw = source.read(4097)
    if len(raw) > 4096 or component_record != {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}:
        raise ValueError("original build timing bytes changed")
    first = f'\tCommand being timed: "{BUILD_COMMAND}"\n'
    rules = [r"[0-9]{1,9}\.[0-9]{2}", r"[0-9]{1,9}\.[0-9]{2}", r"[0-9]{1,5}%",
             r"(?:[0-9]{1,6}:[0-5][0-9]:[0-5][0-9]|[0-9]{1,6}:[0-5][0-9]\.[0-9]{2})"]
    rules += [r"[0-9]{1,16}"] * (len(TIME_FIELDS) - len(rules) - 1) + ["0"]
    pattern = re.escape(first) + "".join(
        re.escape(f"\t{label}: ") + f"({rule})\n" for label, rule in zip(TIME_FIELDS, rules)
    )
    match = re.fullmatch(pattern.encode("ascii"), raw)
    if match is None:
        raise ValueError("unexpected original build timing format")
    values = {label: value.decode("ascii") for label, value in zip(TIME_FIELDS, match.groups())}
    workflow = ".github/workflows/cpp-worker-boundary-qualification.yml"
    recipe = "docker/assessment-cppcheck.Dockerfile"
    tool = root / "toolchain/cppcheck"
    tool_sha, tool_tree = subprocess.check_output(
        ["git", "show", "-s", "--format=%H %T", "HEAD"], cwd=tool, text=True
    ).split()
    if tool_sha != "ac9db3069b9f90e81e126a090b99ad456e122cf8":
        raise ValueError("unexpected official analyzer source")
    return {
        "kind": "original_timed_worker_boundary_build",
        "workflow": workflow,
        "workflow_blob_sha": subprocess.check_output(
            ["git", "rev-parse", f"HEAD:{workflow}"], cwd=root, text=True
        ).strip(),
        "tool_source_repository": "cppcheck-opensource/cppcheck",
        "tool_source_sha": tool_sha, "tool_source_tree": tool_tree,
        "recipe_sha256": sha256((root / recipe).read_bytes()).hexdigest(),
        "build_exit_code": 0, "gnu_time_verbose_c": values,
    }


if __name__ == "__main__":
    result = build(Path("."), workflow_identity(os.environ["GITHUB_SHA"]))
    if (os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("GITHUB_REF") == "refs/heads/qualification/owned-worker-boundary"):
        result["original_build"] = original_build_observation(
            Path("."), result["components"]["cppcheck-build-resources.txt"]
        )
    Path("cppcheck-native-control-receipt.json").write_text(json.dumps(result, sort_keys=True) + "\n")
