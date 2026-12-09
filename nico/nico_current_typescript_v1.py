"""Confined TypeScript execution for an explicitly commissioned, accepted NICO scan."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess

from nico import nico_current_typescript_inputs_v1 as proof
from nico.nico_ci_typescript_evidence_v1 import _json as _read_evidence_json
from nico import nico_owned_typescript_install_v1 as install
from nico import nico_typescript_confined_bridge_v1 as bridge
from nico import nico_ci_typescript_typegen_inputs_v1 as sealer

VERSION = "nico.requester-typescript-observation.v1"
REPO_ID = "1282576027"
WORKFLOW = ".github/workflows/node.js.yml"
JOB = "Frontend validation"
TRUSTED = (WORKFLOW, "scripts/run_phase9_node_scanners.py", "scripts/nico_ci_typescript_check.cjs",
           "nico/nico_ci_typescript_evidence_v1.py", "nico/nico_current_typescript_inputs_v1.py",
           "nico/nico_ci_typescript_typegen_inputs_v1.py", "tools/owned-typecheck-install/package_current_typecheck.py")
BINDING = {"run_id", "scan_id", "snapshot_id", "repository", "repository_id", "commit_sha", "tree_sha",
           "customer_id", "project_id", "source_manifest_sha256", "source_paths_sha256"}
SELECTOR = {"target_commit", "target_tree", "producer_commit", "producer_tree", "run_id", "job_id", "run_attempt"}
INPUTS = {"schema", "web_inventory_sha256", "lockfile_sha256", "configuration_sha256",
          "compiler_version", "compiler_entry_sha256", "compiler_package_sha256", "generated",
          "roots_sha256", "program_sha256", "compiler_reads_sha256", "material_sha256", "diagnostics_sha256"}
CODE = Path("/opt/nico-typescript-producer")
require = proof.require


def _binding(binding):
    require(isinstance(binding, dict) and set(binding) == BINDING and binding["repository"] == sealer.REPO
            and str(binding["repository_id"]) == REPO_ID
            and all(isinstance(binding[k], str) and 0 < len(binding[k]) <= 512 for k in
                    ("run_id", "scan_id", "snapshot_id", "customer_id", "project_id"))
            and all(proof.is_sha(binding[k], 40) for k in ("commit_sha", "tree_sha"))
            and all(proof.is_sha(binding[k], 64) for k in ("source_manifest_sha256", "source_paths_sha256")),
            "typescript_requester_binding")


def _selector(value, binding):
    require(isinstance(value, dict) and set(value) == SELECTOR and
            (value["target_commit"], value["target_tree"]) == (binding["commit_sha"], binding["tree_sha"])
            and all(proof.is_sha(value[k], 40) for k in ("producer_commit", "producer_tree"))
            and all(isinstance(value[k], str) and re.fullmatch("[1-9][0-9]{0,19}", value[k])
                    for k in ("run_id", "job_id", "run_attempt")), "typescript_uncommissioned_source")


def _inputs(value):
    require(isinstance(value, dict) and set(value) == INPUTS and value["schema"] == proof.SCHEMA
            and value["compiler_version"] == bridge.COMPILER_VERSION
            and all(proof.is_sha(value[k], 64) for k in INPUTS if k.endswith("_sha256")),
            "typescript_input_profile")
    generated = value["generated"]
    paths = {proof.GENERATED + name for name in sealer.NAMES}
    require(isinstance(generated, dict) and set(generated) in (paths, paths | {proof.PACKAGE})
            and all(proof.is_sha(h, 64) for h in generated.values()), "typescript_generated_profile")


def _authenticated(selector):
    """Read-only provider metadata. The installed private profile and its labels are untrusted."""
    from nico import nico_ci_typescript_github_v1 as authority
    from nico.nico_ci_typescript_consumer_v1 import Capture

    client = authority._new_client()
    require(client.auth_mode in {"github_app_installation", "server_token"} and
            bool(client.headers.get("Authorization")), "typescript_provider_auth")
    capture = Capture(client, 60)
    run_id, attempt, job_id = (int(selector[k]) for k in ("run_id", "run_attempt", "job_id"))
    commit, tree = selector["producer_commit"], selector["producer_tree"]
    separate_target = selector["target_commit"] != commit
    marker = proof.COMMISSION_STEP if separate_target else proof.STEP
    path = f"/actions/runs/{run_id}"
    run = capture.get(path)
    attempt_record = capture.get(f"{path}/attempts/{attempt}")
    for record in (run, attempt_record):
        require(record.get("id") == run_id and record.get("run_attempt") == attempt
                and record.get("head_sha") == commit and record.get("head_branch") == "main"
                and record.get("event") in ({"workflow_dispatch"} if separate_target else {"push", "workflow_dispatch"})
                and record.get("status") == "completed"
                and record.get("conclusion") == "success"
                and record.get("path") in {WORKFLOW, WORKFLOW + "@refs/heads/main", WORKFLOW + "@main"}
                and all(record.get(key, {}).get("id") == int(REPO_ID)
                        and record[key].get("full_name") == sealer.REPO for key in ("repository", "head_repository")),
                "typescript_producer_attempt")
    workflow = capture.get(f"/actions/workflows/{run['workflow_id']}")
    require(workflow.get("path") == WORKFLOW and workflow.get("id") == attempt_record.get("workflow_id")
            and workflow.get("state") == "active", "typescript_producer_workflow")
    jobs = capture.get(f"{path}/attempts/{attempt}/jobs", {"per_page": 100})
    require(jobs.get("total_count") == len(jobs["jobs"]) <= 100, "typescript_jobs_incomplete")
    selected = [item for item in jobs["jobs"] if item.get("name") == JOB]
    require(len(selected) == 1, "typescript_job_ambiguous")
    job = selected[0]
    require(job.get("id") == job_id and job.get("run_id") == run_id and job.get("head_sha") == commit
            and job.get("status") == "completed" and job.get("conclusion") == "success"
            and job.get("run_attempt", attempt) == attempt, "typescript_producer_job")
    steps = job["steps"]
    markers = [s for s in steps if s["name"].startswith(marker)]
    require(len(markers) == 1, "typescript_producer_marker")
    context = markers[0]["name"][len(marker):]
    require(proof.is_sha(context, 64), "typescript_producer_marker")
    if separate_target:
        required_steps = ("Verify the commissioned NICO target", "Check out commissioned sources as data",
                          "Capture commissioned TypeScript inputs")
    else:
        require(selector["target_tree"] == tree, "typescript_target_tree")
        required_steps = ("Build frontend", "Retain post-build TypeScript evidence")
    for name in ("Checkout repo", "Set up Node", *required_steps, marker + context):
        matches = [s for s in steps if s.get("name") == name]
        require(len(matches) == 1 and matches[0].get("status") == "completed"
                and matches[0].get("conclusion") == "success", "typescript_producer_steps")
    git_commit = capture.get("/git/commits/" + commit)
    require(git_commit.get("sha") == commit and git_commit.get("tree", {}).get("sha") == tree,
            "typescript_producer_tree")
    entries = capture.get("/git/trees/" + tree, {"recursive": "1"})
    require(entries.get("sha") == tree and entries.get("truncated") is False, "typescript_producer_files")
    scripts = {entry["path"]: entry for entry in entries["tree"] if entry["path"] in TRUSTED}
    for name in TRUSTED:
        raw = install._immutable_reader(CODE / name, 512 << 10)
        oid = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False).hexdigest()
        entry = scripts[name]
        require(entry["type"] == "blob" and entry["mode"] in {"100644", "100755"} and entry["sha"] == oid,
                "typescript_unreviewed_producer")
    latest = capture.get(path)
    require(latest.get("run_attempt") == attempt and latest.get("head_sha") == commit
            and latest.get("conclusion") == "success" and latest.get("status") == "completed",
            "typescript_attempt_superseded")
    return context


def _context(binding, selector, inputs, inventory_sha256):
    return {"schema": VERSION, "binding": binding, "producer": selector, "inputs": inputs,
            "source_inventory_sha256": inventory_sha256}


def _verify_observation(observation, raw_bytes, binding):
    _binding(binding)
    require(isinstance(observation, dict) and set(observation) == {
                "schema", "binding", "producer", "inputs", "source_inventory_sha256", "native_sha256"}
            and observation["schema"] == VERSION and binding == observation["binding"], "typescript_observation_scope")
    selector, inputs = observation["producer"], observation["inputs"]
    inventory_sha256 = observation["source_inventory_sha256"]
    require(proof.is_sha(inventory_sha256, 64), "typescript_source_inventory")
    sealer.verify_ordinary_inventory(binding["commit_sha"], binding["tree_sha"], inventory_sha256)
    _selector(selector, binding)
    _inputs(inputs)
    require(isinstance(raw_bytes, bytes) and 0 < len(raw_bytes) <= bridge.MAX_NATIVE_STDOUT
            and proof.digest(raw_bytes) == observation["native_sha256"], "typescript_original_bytes")
    document = _read_evidence_json(raw_bytes)
    require(document["protocol"] == bridge.PROTOCOL and document["repository"] == sealer.REPO
            and (document["commit"], document["tree"]) == (binding["commit_sha"], binding["tree_sha"])
            and proof.is_sha(document["nonce"], 64)
            and document["requester_context_sha256"] == proof.fingerprint(_context(binding, selector, inputs, inventory_sha256)),
            "typescript_original_context")
    native = document["result"]
    reads = {install._trace_path(name): value for name, value in native["read_inputs"].items()}
    program = sorted(install._trace_path(name) for name in native["program_inputs"])
    roots = sorted(install._trace_path(name) for name in native["roots"])
    diagnostics = [{**row, "file": install._trace_path(row["file"]) if row.get("file") is not None else None}
                   for row in native["diagnostics"]]
    require(native["compiler_version"] == inputs["compiler_version"]
            and proof.fingerprint(proof.diagnostic_population(diagnostics)) == inputs["diagnostics_sha256"]
            and roots and len(set(roots)) == len(roots) and len(set(program)) == len(program)
            and set(roots) <= set(program) <= set(reads) and all(proof.is_sha(v, 64) for v in reads.values())
            and all(reads.get(name) == expected for name, expected in inputs["generated"].items())
            and all(proof.GENERATED + name in program for name in sealer.NAMES)
            and reads.get(proof.WEB + "tsconfig.json") == inputs["configuration_sha256"]
            and proof.fingerprint(roots) == inputs["roots_sha256"]
            and proof.fingerprint(program) == inputs["program_sha256"]
            and proof.fingerprint(reads) == inputs["compiler_reads_sha256"], "typescript_compiler_read_mismatch")


def verify_requester_typescript_observation(observation, raw_bytes, expected_binding):
    """Recheck original, privately retained compiler output before issuing either edition."""
    try:
        _verify_observation(observation, raw_bytes, expected_binding)
        return True
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError, UnicodeError):
        return False


def _validated_profile(profile, selector, binding, inventory, inventory_sha256, web_sha256, approved, remaining):
    manifest = _read_evidence_json(proof.read_file(profile, "manifest.json", 2 << 20))
    inputs = manifest["inputs"]
    _inputs(inputs)
    commitment = proof.producer_commitment(
        selector["producer_commit"], selector["producer_tree"], inputs,
        binding["commit_sha"], binding["tree_sha"], inventory_sha256,
    )
    require(commitment == approved, "typescript_commissioned_profile_mismatch")
    require(inputs["web_inventory_sha256"] == web_sha256
            and inputs["configuration_sha256"] == inventory[proof.WEB + "tsconfig.json"]
            and inputs["lockfile_sha256"] == inventory[proof.WEB + "package-lock.json"],
            "typescript_source_inventory")
    material = manifest["material"]
    require(isinstance(material, dict) and 0 < len(material) <= proof.MAX_FILES
            and proof.fingerprint(material) == inputs["material_sha256"], "typescript_material_commitment")
    generated, dependencies, libs = {}, {}, {}
    for path, expected in material.items():
        require(proof.safe_path(path) and proof.is_sha(expected, 64), "typescript_material_member")
        if path in inputs["generated"]:
            dest, relative = generated, path.rsplit("/", 1)[-1]
            require(inputs["generated"][path] == expected, "typescript_generated_bytes")
        elif path.startswith(proof.DEPS):
            dest, relative = dependencies, path[len(proof.DEPS):]
        elif path == proof.COMPILER_PACKAGE and binding["commit_sha"] != sealer.HISTORICAL_COMMIT:
            require(expected == inputs["compiler_package_sha256"], "typescript_compiler_package_read_mismatch")
            dest, relative = libs, "package.json"
        elif path.startswith(proof.LIB) and path.endswith(".d.ts"):
            dest, relative = libs, path[len(proof.LIB):]
        else:
            raise ValueError("typescript_material_namespace")
        raw = proof.read_file(profile, path, min(proof.MAX_FILE, remaining))
        remaining -= len(raw)
        require(proof.digest(raw) == expected, "typescript_material_digest")
        dest[relative] = raw
    require(set(generated) == {p.rsplit("/", 1)[-1] for p in inputs["generated"]}, "typescript_generated_set")
    return inputs, generated, dependencies, libs


def observe(workspace, binding):
    """Only the original accepted worker can enter this path through normal dispatch."""
    try:
        _binding(binding)
        selector = _read_evidence_json(os.environ.get("NICO_REQUESTER_TYPESCRIPT_COMMISSION", "null"))
        _selector(selector, binding)
        source, inventory = proof.assessed_sources(workspace.repo_dir, binding["commit_sha"], binding["tree_sha"])
        inventory_sha256 = proof.fingerprint(inventory)
        web_sha256 = proof.fingerprint({name: inventory[name] for name in source})
        # Both sources of data are untrusted until the protected job commitment
        # and every material digest have been authenticated. No target-supplied paths.
        approved = _authenticated(selector)
        remaining = proof.MAX_BYTES - sum(map(len, source.values()))
        for parent in (Path("/data/nico-private-typescript/profiles"), install.ROOT / "profiles"):
            try:
                inputs, generated, dependencies, libs = _validated_profile(
                    parent / web_sha256, selector, binding, inventory,
                    inventory_sha256, web_sha256, approved, remaining,
                )
            except (KeyError, TypeError, ValueError, OSError, RecursionError):
                continue
            # Never combine files across copies. One complete, authenticated
            # profile must pass before the immutable toolchain is selected.
            break
        else:
            raise ValueError("typescript_commissioned_inputs_unavailable")

        # Tool identity comes only from the immutable installed NICO image,
        # independently of the private input packet.
        runtime_manifest = _read_evidence_json(install._immutable_reader(install.ROOT / "manifest.json", 64 << 10))
        require(runtime_manifest["schema"] == install.SCHEMA and runtime_manifest["producer_commit"] == install._provider_producer()
                and inputs["compiler_entry_sha256"] == runtime_manifest["compiler_entry_sha256"]
                and inputs["compiler_package_sha256"] == runtime_manifest["compiler_package_sha256"],
                "typescript_image_profile")
        runtime = bridge.TrustedCompiler(
            install.ROOT / "node", runtime_manifest["node_sha256"], runtime_manifest["node_version"],
            install.ROOT / "scripts/nico_typecheck_confined_driver_v1.cjs", runtime_manifest["driver_sha256"],
            install.ROOT / "scripts/nico_typecheck_virtual_host_v1.cjs", runtime_manifest["host_sha256"],
            install.ROOT / "typescript/lib/typescript.js", inputs["compiler_entry_sha256"],
            inputs["compiler_package_sha256"], inputs["compiler_version"])
        commit, tree = binding["commit_sha"], binding["tree_sha"]
        producer = selector["producer_commit"]
        pin = sealer.TrustedTypegenPin(producer, commit, tree, inventory_sha256, approved,
                tuple(sorted((p.rsplit("/", 1)[-1], h) for p, h in inputs["generated"].items())),
                current_build_package=(proof.PACKAGE in inputs["generated"] and commit != sealer.HISTORICAL_COMMIT))
        web = {p[len(proof.WEB):]: raw for p, raw in source.items()}
        mounts = {"source": web, "generated": generated, "dependencies": dependencies, "compilerLibs": libs}
        policy = bridge.OwnedTypeScriptPolicy(producer, pin, tuple(sorted(
                    (name, bridge._mount_digest(data)) for name, data in mounts.items())))
        context = _context(binding, selector, inputs, inventory_sha256)
        observed = bridge.run_owned_native_bridge(
            policy=policy, verified_producer_commit=producer, assessed=bridge.AssessedIdentity(sealer.REPO, commit, tree),
            verified_source_inventory=inventory, source_mount=web, private_generated_bundle=sealer._pack(pin.manifest(), generated),
            dependency_mount=dependencies, compiler_lib_mount=libs, runtime=runtime, requester_context=proof.fingerprint(context))
        if observed["outcome"] != "compiler_observed":
            return observed
        observation = {**context, "native_sha256": observed["native_sha256"]}
        require(verify_requester_typescript_observation(observation, observed["_native_stdout"], binding),
                "typescript_live_capture_mismatch")
        observed.update(producer_commit=producer, target_commit=commit, target_tree=tree,
                        requester_typescript_observation=observation)
        return observed
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RecursionError, subprocess.SubprocessError):
        return {"outcome": "unavailable", "reason": "requester_typescript_inputs_or_producer_unverified"}
