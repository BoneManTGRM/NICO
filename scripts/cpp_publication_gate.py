"""Verify the approved Actions run and the actual handoff ZIP before publication.

Publication and retrieval each authenticate the original GitHub qualification.
Retrieval also checks the independent publication and both stored ZIPs.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

REPO = "BoneManTGRM/NICO"
REPO_ID = 1282576027
MAIN = "refs/heads/main"
OWNED = "refs/heads/qualification/owned-requester-evidence"
QUALIFICATION = ".github/workflows/cpp-full-project-release.yml"
PUBLICATION = ".github/workflows/cpp-full-project-publication.yml"
RETRIEVAL = ".github/workflows/cpp-full-project-retrieval.yml"
# The existing Docker archive budget is 3 GiB. Allow room for the collection.
MAX_HANDOFF = 4 * 1024**3


def _pin(name, pattern):
    value = os.environ.get(name, "")
    if not re.fullmatch(pattern, value):
        raise ValueError("image_release_identity_invalid")
    return value


def _number(name):
    return int(_pin(name, r"[1-9][0-9]{0,19}"))


def check_checkout(job):
    env = os.environ
    ref = env.get("GITHUB_REF")
    sha = _pin("NICO_IMAGE_SOURCE_SHA", "[0-9a-f]{40}")
    tree = _pin("NICO_IMAGE_SOURCE_TREE_SHA", "[0-9a-f]{40}")
    workflow = RETRIEVAL if job == "verify-image" else PUBLICATION
    if job == "qualify-image":
        workflow = QUALIFICATION
        scope = _pin("NICO_IMAGE_SCOPE", "owned-controls|full-benchmark")
        allowed = {MAIN, OWNED} if scope == "owned-controls" else {MAIN}
    else:
        allowed = {MAIN}
    if (ref not in allowed or env.get("GITHUB_JOB") != job
            or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("GITHUB_REPOSITORY") != REPO or env.get("GITHUB_REPOSITORY_ID") != str(REPO_ID)
            or env.get("GITHUB_RUN_ATTEMPT") != "1" or env.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or env.get("GITHUB_WORKFLOW_REF") != f"{REPO}/{workflow}@{ref}"
            or env.get("GITHUB_WORKFLOW_SHA") != sha or env.get("GITHUB_SHA") != sha
            or subprocess.check_output(["git", "show", "-s", "--format=%H %T", "HEAD"],
                                       text=True).strip() != f"{sha} {tree}"):
        raise ValueError("image_release_identity_invalid")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], check=True)


def publication_pins():
    run = _number("NICO_IMAGE_QUALIFICATION_RUN_ID")
    publication = _number("NICO_IMAGE_PUBLICATION_RUN_ID" if os.environ.get("GITHUB_JOB") == "verify-image"
                          else "GITHUB_RUN_ID")
    if run == publication:
        raise ValueError("image_release_identity_invalid")
    return {
        "source_tree_sha": _pin("NICO_IMAGE_SOURCE_TREE_SHA", "[0-9a-f]{40}"),
        "qualification_workflow_ref": f"{REPO}/{QUALIFICATION}@{MAIN}",
        "qualification_run_id": run,
        "qualification_run_attempt": 1,
        "publication_run_attempt": 1,
        "qualification_artifact_id": _number("NICO_IMAGE_QUALIFICATION_ARTIFACT_ID"),
        "qualification_artifact_sha256": _pin("NICO_IMAGE_QUALIFICATION_ARTIFACT_SHA256", "[0-9a-f]{64}"),
        "publication_run_id": publication,
        "workflow_ref": f"{REPO}/{PUBLICATION}@{MAIN}",
    }


def retrieval_pins():
    pins = publication_pins()
    run = _number("GITHUB_RUN_ID")
    artifact = _number("NICO_IMAGE_PUBLICATION_ARTIFACT_ID")
    if (run in {pins["qualification_run_id"], pins["publication_run_id"]}
            or artifact == pins["qualification_artifact_id"]):
        raise ValueError("image_release_identity_invalid")
    return {
        "retrieval_workflow_ref": f"{REPO}/{RETRIEVAL}@{MAIN}",
        "retrieval_run_id": run, "retrieval_run_attempt": 1,
        "publication_artifact_id": artifact,
        "publication_artifact_sha256": _pin("NICO_IMAGE_PUBLICATION_ARTIFACT_SHA256", "[0-9a-f]{64}"),
        "publication_sha256": _pin("NICO_IMAGE_PUBLICATION_SHA256", "[0-9a-f]{64}"),
    }


def anchor_handoff(path):
    """Only a full benchmark can yield a promotable handoff."""
    check_checkout("qualify-image")
    if os.environ["NICO_IMAGE_SCOPE"] != "full-benchmark":
        raise ValueError("image_full_benchmark_required")
    manifest = json.loads(path.read_bytes())
    if (manifest.get("schema") != "nico.qualified-image-handoff.v3"
            or manifest.get("source_sha") != os.environ["GITHUB_SHA"]):
        raise ValueError("image_release_source_mismatch")
    manifest.update(source_tree_sha=os.environ["NICO_IMAGE_SOURCE_TREE_SHA"],
                    qualification_run_id=_number("GITHUB_RUN_ID"), qualification_run_attempt=1,
                    qualification_workflow_ref=os.environ["GITHUB_WORKFLOW_REF"])
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() + b"\n"
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _api(path):
    return json.loads(subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", f"repos/{REPO}/{path}"], timeout=40))


def _matches(actual, expected):
    return isinstance(actual, dict) and all(type(actual.get(k)) is type(v) and actual[k] == v
                                            for k, v in expected.items())


def _confirm_artifact(read, *, run_id, workflow, name, artifact_id, digest):
    sha = os.environ["GITHUB_SHA"]
    run = read(f"actions/runs/{run_id}")
    if (not _matches(run, dict(id=run_id, path=workflow, event="workflow_dispatch",
                               head_branch="main", head_sha=sha, run_attempt=1,
                               status="completed", conclusion="success"))
            or not all(_matches(run.get(key), dict(id=REPO_ID, full_name=REPO))
                       for key in ("repository", "head_repository"))):
        raise ValueError("image_qualification_run_invalid")
    artifact = read(f"actions/artifacts/{artifact_id}")
    if (not _matches(artifact, dict(id=artifact_id, expired=False, name=name, digest="sha256:" + digest))
            or type(artifact.get("size_in_bytes")) is not int
            or not 0 < artifact["size_in_bytes"] <= MAX_HANDOFF
            or not _matches(artifact.get("workflow_run"), dict(id=run_id, head_sha=sha, head_branch="main",
                                                               repository_id=REPO_ID, head_repository_id=REPO_ID))):
        raise ValueError("image_qualification_artifact_invalid")


def confirm_qualification(read=_api, *, retrieval=False):
    check_checkout("verify-image" if retrieval else "verify-qualification")
    pins = publication_pins()
    more = retrieval_pins() if retrieval else None
    sha = os.environ["GITHUB_SHA"]
    run_id = pins["qualification_run_id"]
    anchor = _pin("NICO_IMAGE_HANDOFF_SHA256", "[0-9a-f]{64}")
    _confirm_artifact(read, run_id=run_id, workflow=QUALIFICATION,
                      name=f"full-project-image-handoff-{sha}-{run_id}-1",
                      artifact_id=pins["qualification_artifact_id"],
                      digest=pins["qualification_artifact_sha256"])
    if retrieval:
        publication = pins["publication_run_id"]
        _confirm_artifact(read, run_id=publication, workflow=PUBLICATION,
                          name=f"cpp-image-publication-{sha}-{publication}",
                          artifact_id=more["publication_artifact_id"], digest=more["publication_artifact_sha256"])
        name = "cpp-image-publication-intent-" + anchor
        retained = read(f"actions/runs/{publication}/artifacts?per_page=100")
        artifacts = retained.get("artifacts") if isinstance(retained, dict) else None
        if (not isinstance(artifacts, list) or len(artifacts) > 100
                or not _matches(retained, dict(total_count=len(artifacts)))
                or sum(_matches(item, dict(name=name, expired=False)) for item in artifacts) != 1):
            raise ValueError("image_publication_intent_missing")
        return
    # The intent is retained for longer than the handoff. A missing terminal
    # receipt must never let a second dispatch replay an uncertain push.
    intents = read("actions/artifacts?name=cpp-image-publication-intent-" + anchor)
    if not _matches(intents, dict(total_count=0, artifacts=[])):
        raise ValueError("image_publication_already_reserved")


def _verified_member(archive, digest, name, file_digest):
    with archive.open("rb") as handle:
        if (not 0 < os.fstat(handle.fileno()).st_size <= MAX_HANDOFF
                or hashlib.file_digest(handle, "sha256").hexdigest() != digest):
            raise ValueError("image_qualification_digest_invalid")
        handle.seek(0)
        with zipfile.ZipFile(handle) as bundle:
            if bundle.namelist().count(name) != 1 or bundle.getinfo(name).file_size > 65536:
                raise ValueError("image_qualification_archive_invalid")
            raw = bundle.read(name)
    if hashlib.sha256(raw).hexdigest() != file_digest:
        raise ValueError("image_release_receipt_digest_invalid")
    return raw


def verify_downloads(directory, target, recipe):
    pins = publication_pins()
    more = retrieval_pins()
    anchor = _pin("NICO_IMAGE_HANDOFF_SHA256", "[0-9a-f]{64}")
    manifest = json.loads(_verified_member(directory / "full-project.zip",
        pins["qualification_artifact_sha256"], "handoff.json", anchor))
    raw = _verified_member(directory / "publication.zip", more["publication_artifact_sha256"],
                           "publication.json", more["publication_sha256"])
    receipt = json.loads(raw)
    if (not _matches(manifest, dict(schema="nico.qualified-image-handoff.v3",
            source_sha=os.environ["GITHUB_SHA"], source_tree_sha=pins["source_tree_sha"],
            qualification_run_id=pins["qualification_run_id"], qualification_run_attempt=1,
            qualification_workflow_ref=pins["qualification_workflow_ref"],
            recipe_sha256=hashlib.sha256(recipe.read_bytes()).hexdigest()))
            or not _matches(receipt, pins)
            or not _matches(receipt, dict(source_sha=manifest["source_sha"], handoff_sha256=anchor,
                image_config_id=manifest["image_config_id"], recipe_sha256=manifest["recipe_sha256"],
                full_project_collection_sha256=manifest["full_project_collection_sha256"]))):
        raise ValueError("image_release_source_mismatch")
    target.mkdir(mode=0o700)
    (target / "publication.json").write_bytes(raw)


def extract_handoff(archive, destination):
    pins = publication_pins()
    with archive.open("rb") as handle:
        if (not 0 < os.fstat(handle.fileno()).st_size <= MAX_HANDOFF
                or hashlib.file_digest(handle, "sha256").hexdigest() != pins["qualification_artifact_sha256"]):
            raise ValueError("image_qualification_digest_invalid")
        handle.seek(0)
        with zipfile.ZipFile(handle) as bundle:
            files = bundle.infolist()
            if (len(files) > 100000 or sum(item.file_size for item in files) > MAX_HANDOFF
                    or len({item.filename for item in files}) != len(files)):
                raise ValueError("image_qualification_archive_invalid")
            destination.mkdir(mode=0o700)
            for item in files:
                name = item.filename.removesuffix("/")
                if ("\\" in name or any(part in ("", ".", "..") for part in name.split("/"))
                        or not (name in {"handoff.json", "image.tar", "qualification.json", "collection"}
                                or name.startswith("collection/"))):
                    raise ValueError("image_qualification_archive_invalid")
                if name == "handoff.json" and item.file_size > 65536:
                    raise ValueError("image_qualification_archive_invalid")
                if not item.is_dir():
                    target = destination / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(item) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output, 1024**2)
    manifest = (destination / "handoff.json").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != _pin("NICO_IMAGE_HANDOFF_SHA256", "[0-9a-f]{64}"):
        raise ValueError("image_promotion_handoff_mismatch")


if __name__ == "__main__":
    mode, = sys.argv[1:]
    if mode == "verify-qualification":
        confirm_qualification()
    elif mode == "verify-image":
        confirm_qualification(retrieval=True)
    elif mode == "verify-downloads":
        verify_downloads(Path(os.environ["RUNNER_TEMP"]), Path("image-publication"),
                         Path("docker/assessment-full-project-fuzz.Dockerfile"))
    elif mode == "anchor":
        digest = anchor_handoff(Path("full-project-image-handoff/handoff.json"))
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("sha256=" + digest, file=output)
    elif mode == "extract":
        archive = Path(os.environ["RUNNER_TEMP"]) / "full-project.zip"
        extract_handoff(archive, Path("full-project-image-handoff"))
        archive.unlink()
    elif mode in ("qualify-image", "publish-image"):
        check_checkout(mode)
    else:
        raise SystemExit("unknown image gate")
