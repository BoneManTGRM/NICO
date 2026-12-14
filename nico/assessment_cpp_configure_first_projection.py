"""Backend reconstruction of configure-first C/C++ native artifacts.

No assessed code executes here. Exact retained native bytes are read back from
the immutable PostgreSQL artifact store and passed through the same controller
validators that qualified the worker output.
"""
from __future__ import annotations
from copy import deepcopy
import gzip
import hashlib
import io

from nico.assessment_cpp_configure_first_contract import RUNTIME_SCHEMAS, SCHEMA_V4
from nico.assessment_worker_jobs import _digest
from nico.assessment_worker_receipts import canonical_bytes

MAX_COMPRESSED = 8 * 1024 * 1024
MAX_RAW = 64 * 1024 * 1024
BASE_CONFIGURE_FIRST_ARTIFACTS = frozenset({
    "project-compilation-database", "project-generated-context", "project-compiler-evidence",
    "project-static-environment", "project-static-evidence", "project-baseline-evidence",
})


def _read_artifact(store, identity, reference, key):
    if (not isinstance(reference,dict) or reference.get("key")!=key
            or reference.get("storage_backend")!="postgres"
            or not isinstance(reference.get("artifact_id"),str)
            or not reference["artifact_id"].startswith("scanartifact_")):
        raise ValueError("worker_configure_first_artifact_reference_invalid")
    stored=store.get(reference["artifact_id"],limit=MAX_COMPRESSED)
    expected={"run_id":identity.run_id,"scan_id":identity.scan_id,"customer_id":identity.customer_id,
        "project_id":identity.project_id,"repository":identity.repository_id,"commit_sha":identity.revision,
        "scanner_name":"cppcheck:"+key}
    if (not isinstance(stored,dict) or stored.get("binding")!=expected or stored.get("compressed") is None
            or stored.get("sha256")!=reference.get("sha256")
            or stored.get("gzip_sha256")!=reference.get("gzip_sha256")
            or stored.get("compressed_bytes")!=reference.get("gzip_bytes")):
        raise ValueError("worker_configure_first_artifact_binding_invalid")
    compressed=stored["compressed"]
    if (not isinstance(compressed, bytes) or not 0 < len(compressed) <= MAX_COMPRESSED
            or len(compressed) != reference.get("gzip_bytes")
            or hashlib.sha256(compressed).hexdigest() != reference.get("gzip_sha256")):
        raise ValueError("worker_configure_first_artifact_digest_invalid")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(compressed),mode="rb") as stream:
            raw=stream.read(min(MAX_RAW,reference.get("retained_bytes",0))+1)
    except (gzip.BadGzipFile,EOFError,OSError) as exc:
        raise ValueError("worker_configure_first_artifact_gzip_invalid") from exc
    if (len(raw)!=reference.get("retained_bytes") or len(raw)>MAX_RAW
            or hashlib.sha256(raw).hexdigest()!=reference.get("sha256")):
        raise ValueError("worker_configure_first_artifact_digest_invalid")
    return raw


def _population(values):
    return len(values),hashlib.sha256(canonical_bytes(values)).hexdigest()


def reconstruct_configure_first(identity, contract, receipt, store):
    from nico.assessment_cpp_full_project import _database,_json
    from nico.assessment_cpp_project_snapshot import validate_project_snapshot
    from nico.assessment_cpp_project_compiler import project_compiler_request,validate_project_compiler
    from nico.assessment_cpp_static_environment import environment_request,validate_environment
    from nico.assessment_cpp_project_static import project_static_request,validate_project_static
    from nico.assessment_cpp_clang_fallback import clang_fallback_request,validate_clang_fallback,merge_static_analysis
    native=receipt["native"]; refs=native["artifacts"]; targets=receipt["target_hashes"]
    runtime_contract=contract["configuration"].get("schema") in RUNTIME_SCHEMAS
    required = BASE_CONFIGURE_FIRST_ARTIFACTS | ({"project-runtime-evidence"} if runtime_contract else set())
    missing = required - refs.keys()
    if missing and (native.get("complete_execution") is not False or "project-baseline-evidence" in missing):
        raise ValueError("worker_configure_first_artifact_population_invalid")
    from nico.assessment_cpp_baseline_evidence import validate_retained_baseline
    baseline_raw = _read_artifact(store, identity, refs["project-baseline-evidence"], "project-baseline-evidence")
    baseline = validate_retained_baseline(
        baseline_raw, targets, contract["configuration"], contract["image_digest"], native)
    partial = {"baseline": baseline, "analysis": {"complete": False, "analyzed_contexts": []}}
    if "project-compilation-database" in missing:
        return partial
    database=_read_artifact(store,identity,refs["project-compilation-database"],"project-compilation-database")
    if hashlib.sha256(database).hexdigest()!=native["compilation_database_sha256"]:
        raise ValueError("worker_configure_first_database_mismatch")
    contexts=_database(database,None,"/work/build",nested=True,source_targets=targets)
    if native["configured_invocations"] != contexts["context_count"]:
        raise ValueError("worker_configure_first_summary_mismatch")
    # Runtime collection precedes the isolated static stage. Its independently
    # bound results remain useful even when static evidence is missing.
    runtime=None
    if runtime_contract and "project-runtime-evidence" not in missing:
        runtime_raw = _read_artifact(store, identity, refs["project-runtime-evidence"], "project-runtime-evidence")
        scope = contract["configuration"]["runtime_scope"]
        if contract["configuration"]["schema"] == SCHEMA_V4:
            from nico.assessment_cpp_ctest_sanitizer_evidence import validate_retained_ctest_sanitizers
            runtime = validate_retained_ctest_sanitizers(
                runtime_raw, targets, native["project_options"], scope, baseline["required"], baseline_contexts=contexts)
        else:
            from nico.assessment_cpp_runtime_scope import validate_retained_runtime
            runtime = validate_retained_runtime(runtime_raw, targets, native["project_options"], scope)
        if (native.get("runtime_complete") is not runtime["summary"]["complete"]
                or native.get("runtime_plan_sha256")!=hashlib.sha256(canonical_bytes(runtime["plan"])).hexdigest()
                or native.get("runtime_summary_sha256")!=hashlib.sha256(canonical_bytes(runtime["summary"])).hexdigest()
                or native.get("runtime_duration_ms")!=runtime["duration_ms"]):
            raise ValueError("worker_configure_first_summary_mismatch")
    partial.update(contexts=contexts, runtime=runtime)
    if missing & {"project-generated-context", "project-compiler-evidence"}:
        return partial
    snapshot_raw=_read_artifact(store,identity,refs["project-generated-context"],"project-generated-context")
    snapshot=validate_project_snapshot(_json(snapshot_raw),contexts)
    compiler_raw=_read_artifact(store,identity,refs["project-compiler-evidence"],"project-compiler-evidence")
    compiler_request=project_compiler_request(database,targets,snapshot,extended_budget=True)
    compiler=validate_project_compiler(compiler_raw,compiler_request)
    for prefix, values in (("project_compiler_required", compiler["required_contexts"]),
                           ("project_compiler_checked", compiler["checked_contexts"])):
        if _population(values) != (native[prefix + "_count"], native[prefix + "_sha256"]):
            raise ValueError("worker_configure_first_summary_mismatch")
    if native["project_compiler_complete"] is not compiler["complete"]:
        raise ValueError("worker_configure_first_summary_mismatch")
    if missing & {"project-static-environment", "project-static-evidence"}:
        return {**partial, "compiler": compiler}
    env_raw=_read_artifact(store,identity,refs["project-static-environment"],"project-static-environment")
    env_request=environment_request(compiler_request,compiler_raw,contract["image_digest"])
    environment=validate_environment(env_raw,env_request)
    static_raw=_read_artifact(store,identity,refs["project-static-evidence"],"project-static-evidence")
    static_request=project_static_request(database,targets,snapshot,compiler_raw,
        extended_compiler_budget=True,environment=environment)
    primary=validate_project_static(static_raw,static_request)
    analysis=primary
    if "project-static-clang-fallback" in refs:
        fallback_raw=_read_artifact(store,identity,refs["project-static-clang-fallback"],"project-static-clang-fallback")
        fallback_schema=_json(fallback_raw).get('schema')
        fallback_request=clang_fallback_request(static_request,primary,
            extended_budget=fallback_schema in ('nico.cpp-clang-fallback-evidence.v2',
                                               'nico.cpp-clang-fallback-evidence.v4'),
            contention_aware=fallback_schema=='nico.cpp-clang-fallback-evidence.v4')
        fallback=validate_clang_fallback(fallback_raw,fallback_request,static_request)
        analysis=merge_static_analysis(primary,fallback)
    checks=[
        ("project_static_required",analysis["required_contexts"]),
        ("project_static_analyzed",analysis["analyzed_contexts"]),
        ("project_static_findings",analysis["findings"]),
        ("project_static_limitations",analysis["limitations"]),
        ("project_static_modeled_inputs",analysis.get("modeled_inputs") or []),
    ]
    fallback=analysis.get("clang_fallback") or {}
    checks += [("clang_fallback_required",fallback.get("required_contexts") or []),
               ("clang_fallback_analyzed",fallback.get("analyzed_contexts") or [])]
    for prefix,values in checks:
        count,digest=_population(values)
        if native[prefix+"_count"]!=count or native[prefix+"_sha256"]!=digest:
            raise ValueError("worker_configure_first_summary_mismatch")
    if (native["project_static_complete"] is not analysis["complete"]
            or native["clang_fallback_complete"] is not fallback.get("complete")):
        raise ValueError("worker_configure_first_summary_mismatch")
    return {"contexts":contexts,"snapshot":snapshot,"compiler":compiler,
            "environment":environment,"analysis":analysis,"primary":primary,"runtime":runtime,"baseline":baseline}


def project_configure_first_record(record, identity, contract, receipt, reconstruction):
    native=receipt["native"]; analysis=reconstruction["analysis"]; runtime=reconstruction.get("runtime")
    # Independent compiler, baseline and runtime observations survive a later
    # static-analysis failure. Only the completed static projection earns
    # scanner completion or a canonical finding population below.
    output = deepcopy(record)
    build = output.get("cpp_build_evidence", {})
    projection = {}
    if runtime is not None:
        build["runtime_scope"] = deepcopy(runtime["summary"])
        if runtime.get("native_evidence_sha256"):
            projection["runtime_native_sha256"] = runtime["native_evidence_sha256"]
    baseline = reconstruction.get("baseline")
    if baseline is not None:
        build["baseline_native_evidence"] = deepcopy(baseline)
        projection["baseline_native_sha256"] = baseline["native_evidence_sha256"]
    compiler = reconstruction.get("compiler")
    if compiler is not None:
        projection["compiler_native_sha256"] = compiler["native_evidence_sha256"]
        projection["compilation_database_sha256"] = native["compilation_database_sha256"]
    contexts = reconstruction.get("contexts")
    # Merged coverage is used only to reconcile the producer and preserve
    # candidate findings. Cppcheck gets credit for its own validated rows.
    primary = reconstruction.get("primary", analysis)
    analyzed = set(primary.get("analyzed_contexts", []))
    if contexts is not None:
        rows = contexts["contexts"]
        units = {(row["origin"], row["path"]) for row in rows}
        gaps = {(row["origin"], row["path"]) for row in rows if row["context_id"] not in analyzed}
        output["cppcheck_source_coverage"].update(
            requested_target_count=len(units), observed_target_count=len(units - gaps),
        )
    if contexts is not None and compiler is not None:
        checked = set(compiler["checked_contexts"])
        build["compilation_scope"] = {
            "database_sha256": contexts["database_sha256"],
            "compiler_sha256": compiler["native_evidence_sha256"],
            "gcc_invocations": sum(row["arguments"][0] == "/usr/local/bin/gcc" for row in rows),
            "gxx_invocations": sum(row["arguments"][0] == "/usr/local/bin/g++" for row in rows),
            "required_contexts": len(rows), "checked_contexts": len(checked),
            "original_units": len(contexts["original_units"]), "generated_units": len(contexts["generated_units"]),
        }
        output["cppcheck_source_coverage"].update(
            configuration_aware=True,
            header_context_verified=(compiler.get("complete") is True
                and compiler.get("unvisited_source_headers") == []
                and compiler.get("unvisited_generated_headers") == []))
    if primary.get("native_evidence_sha256"):
        projection["static_native_sha256"] = primary["native_evidence_sha256"]
        coverage = output["cppcheck_source_coverage"]
        coverage.update(
            required_context_count=len(primary["required_contexts"]),
            analyzed_context_count=len(analyzed),
            analyzed_contexts_sha256=_population(primary["analyzed_contexts"])[1],
            limitations=deepcopy(analysis["limitations"]),
            limitations_count=len(analysis["limitations"]),
            all_repository_configurations_analyzed=primary["complete"] is True,
            analyzer_header_coverage_verified=primary.get("analyzer_header_coverage_verified") is True)
        if "attempted_contexts" in primary:
            output["execution_observed_for_this_report"] = bool(primary["attempted_contexts"])
        fallback = analysis.get("clang_fallback")
        if fallback:
            coverage["clang_fallback"] = {
                "required_context_count": len(fallback["required_contexts"]),
                "analyzed_context_count": len(fallback["analyzed_contexts"]),
                "native_evidence_sha256": fallback["native_evidence_sha256"],
                "complete": fallback["complete"],
            }
        if primary["complete"] is not True:
            timeout = primary.get("timed_out") is True
            truncated = primary.get("output_truncated") is True
            output.update(completed=False, verified_complete=False, verified_for_this_report=False,
                returncode_valid=False, exit_code=None, timed_out=timeout, output_truncated=truncated,
                output_capture_complete=not truncated)
            if timeout:
                output.update(status="timed_out", reason="Cppcheck timed out on a required compilation context.")
            elif native["complete_execution"] is True:
                output.update(status="partial", reason="Clang fallback covered contexts that Cppcheck did not complete.")
    if build:
        output["cpp_build_evidence"] = build
    if projection:
        output.setdefault("worker_provenance", {})["canonical_projection"] = projection
    if analysis["complete"] is not True:
        return output
    execution_complete = (primary["complete"] is True and native["complete_execution"] is True
        and (runtime is None or runtime["summary"]["complete"] is True))
    output.pop("unprojected_finding_count", None)
    findings=[]
    primary_ref=native["artifacts"]["project-static-evidence"]["artifact_id"]
    fallback_ref=(native["artifacts"].get("project-static-clang-fallback") or {}).get("artifact_id")
    for value in analysis["findings"]:
        finding=deepcopy(value)
        finding.update(commit_sha=identity.revision,configuration_sha256=receipt["configuration_sha256"])
        ref=fallback_ref if finding.get("analyzer")=="clang-static-analyzer" and fallback_ref else primary_ref
        finding["evidence_reference"]="worker_artifact:"+ref
        finding["observation_id"]="cppcheck_"+_digest({k:finding.get(k) for k in
            ("rule_id","path","line","column","context_id","source_sha256","commit_sha","configuration_sha256")})
        findings.append(finding)
    attempted = primary.get("attempted_contexts", primary["analyzed_contexts"])
    output.update(execution_observed_for_this_report=bool(attempted),
        findings=findings, finding_count=len(findings), canonical_findings_projected=True)
    if execution_complete and reconstruction.get("baseline", {}).get("collection_complete") is True:
        output.update(status="completed",completed=True,verified_complete=True,
            verified_for_this_report=True,returncode_valid=True,reason="")
    # Otherwise retain the producer's failure and incomplete/invalid-exit flags.
    # Canonical projection proves observation identity, not whole-scope success.
    projection["finding_population_sha256"] = hashlib.sha256(canonical_bytes(findings)).hexdigest()
    return output
