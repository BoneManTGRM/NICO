from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

import pytest

from nico.assessment_worker_jobs import JobIdentity
from nico.assessment_worker_receipts import canonical_bytes
from scripts.owned_requester_cpp_source import FIXTURES, FIXTURE_COMMIT, FIXTURE_TREE, IMAGE_CONFIG, IMAGE_MANIFEST, owned_source
from tests.test_self_serve_requester_handoff import FORM


def test_owned_requester_client_matches_the_direct_return_root():
    import ssl
    import httpx
    from scripts.owned_native_frontend import _requester_client
    from scripts import requester_mounted_webkit_proof as mounted

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with _requester_client(1, tls) as client:
        assert client.base_url == httpx.URL(mounted._ORIGIN + "/")
        assert client.headers["Origin"] == mounted._ORIGIN
        assert not client.follow_redirects and len(client.cookies.jar) == 0


@pytest.mark.parametrize(("status", "change_headers", "change_content", "valid"), [
    (200, {}, False, True),
    (200, {}, True, False),
    (200, {"Content-Language": "en"}, False, False),
    (200, {"Cache-Control": "public"}, False, False),
    (200, {"Cache-Control": "public, private, no-store"}, False, False),
    (200, {"Content-Type": "application/json"}, False, False),
    (404, {}, False, False),
])
def test_owned_proof_checks_both_exact_private_reads(status, change_headers, change_content, valid):
    import json
    import httpx
    from scripts.qualify_owned_requester_native import _verify_repeated_download

    calls = []
    data = b"%PDF-owned-inert-fixture"
    private = {"Content-Type": "application/pdf", "Content-Language": "es-MX", "Cache-Control": "private, no-store"}

    def read(request):
        assert request.method == "POST" and request.url.path == "/requester/self-serve/download"
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return httpx.Response(200, headers=private, content=data)
        return httpx.Response(status, headers=private | change_headers, content=data + b"-changed" if change_content else data)

    with httpx.Client(transport=httpx.MockTransport(read), base_url="https://owned.invalid") as client:
        if valid:
            assert _verify_repeated_download(client, "owned-run", "es-MX", data) == data
        else:
            with pytest.raises(AssertionError, match="private retained edition"):
                _verify_repeated_download(client, "owned-run", "es-MX", data)
    assert calls == [{"run_id": "owned-run", "locale": "es-MX"}] * 2


@pytest.mark.parametrize("defect", ["none", "wrong-run", "human", "bad-count", "mixed-language"])
def test_owned_download_proof_checks_certificate_identity_and_native_language(defect):
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from nico.comprehensive_authorized_report_v1 import AUTOMATED_AUTHORIZER_ROLE, build_authorized_report_pdf
    from scripts.qualify_owned_requester_native import _verify_native_pdf

    source = BytesIO()
    pdf = Canvas(source, invariant=1)
    body = [
        "C/C++ project execution: build completed.",
        "Baseline native tests: executed=1/1; passed=1/1.",
        "ASan CTest: 1/1 tests passed.", "UBSan CTest: 1/1 tests passed.",
        "Isolated binary replays / address: 1/1 bound; 1/1 passed.",
        "Isolated binary replays / undefined: 1/1 bound; 1/1 passed.",
    ]
    if defect == "bad-count":
        body[2] = "ASan CTest: 0/1 tests passed."
    if defect == "mixed-language":
        body.append("UBSan CTest: 1/1 pruebas aprobadas.")
    text = pdf.beginText(40, 750)
    for line in body:
        text.textLine(line)
    pdf.drawText(text)
    pdf.save()
    run = "comprun_" + "7" * 32
    commit = FIXTURES["mixed"].commit
    content = build_authorized_report_pdf(source.getvalue(),
        identity={"run_id": run, "repository": FORM["repository"], "commit_sha": commit},
        delivery_authorization={"authorizer_identity": "NICO", "authorizer_role": AUTOMATED_AUTHORIZER_ROLE},
        source_pdf_sha256=sha256(source.getvalue()).hexdigest(),
        authorization_mode="human" if defect == "human" else "automated", report_language="en")
    if defect == "none":
        _verify_native_pdf(content, "en", run, commit)
    else:
        with pytest.raises((AssertionError, ValueError)):
            _verify_native_pdf(content, "en", "comprun_" + "8" * 32 if defect == "wrong-run" else run, commit)


def test_owned_native_worker_failure_only_exposes_source_locations_and_known_codes():
    from scripts.qualify_owned_requester_native import OwnedWorkerFailure, _worker_failure_marker

    run = "comprun_5251" + "a" * 28
    try:
        raise ValueError("private report contents")
    except ValueError as error:
        assert _worker_failure_marker(error) == "ValueError"
    marker = "worker_http_rejected assessment_worker_consumer.py:165"
    assert str(OwnedWorkerFailure(run, marker)) == f"{run} {marker}"
    for malformed in ("worker_private report.py:3", "ValueError private.py:1",
                      "AssertionError /tmp/secret:1", "ValueError worker_secret", ""):
        assert str(OwnedWorkerFailure(run, malformed)) == "details unavailable"
    assert str(OwnedWorkerFailure("foreign", marker)) == "details unavailable"


@pytest.mark.parametrize("variant", ["cpp-only", "c-only", "mixed"])
def test_owned_requester_uses_exact_materializer_and_rejects_foreign_job(tmp_path, monkeypatch, variant):
    expected = FIXTURES[variant]
    pulls = []
    def verified_pull(config, manifest, repo, root, checkpoint):
        pulls.append((config, manifest, repo, root))
        return {"image_config_id": config, "image_manifest": manifest}
    monkeypatch.setattr("scripts.owned_requester_cpp_source.provision_image", verified_pull)
    contract, acquire, names = owned_source(tmp_path, IMAGE_CONFIG, variant=variant)
    assert contract["configuration"]["expected_tree_sha"] == expected.tree
    identity = JobIdentity("github-user-12", "github-repository-78", "comprun_5251" + "1" * 28,
                           "owned-scan", FORM["repository"], expected.commit,
                           sha256(canonical_bytes(contract)).hexdigest(), "a" * 40)
    job = {"identity": asdict(identity), "contract": contract, "deadline_epoch": time.time() + 30,
           "source_access": {"mode": "anonymous_public", "credential_used": False}}
    dest = tmp_path / "worker"
    dest.mkdir(mode=0o700)
    source, evidence = acquire(job, dest, lambda: None)
    assert evidence["commit_sha"] == expected.commit and evidence["tree_sha"] == expected.tree
    assert evidence["image_config_id"] == IMAGE_CONFIG and evidence["image_manifest"] == IMAGE_MANIFEST
    assert evidence["population_sha256"] == expected.population and evidence["materialized_count"] == len(names)
    assert len(names) == (7 if variant == "cpp-only" else 5)
    assert {name: sha256((source / name).read_bytes()).hexdigest() for name in names} == evidence["inputs"]
    assert evidence["assessed_code_executed"] is False and not evidence["excluded_entries"]
    for field, replacement in (("repository_id", "another/repository"), ("revision", "b" * 40),
                               ("contract_sha256", "e" * 64)):
        foreign = deepcopy(job)
        foreign["identity"][field] = replacement
        with pytest.raises(ValueError, match="owned_source_job_mismatch"):
            acquire(foreign, dest, lambda: None)
    changed = deepcopy(job)
    changed["contract"]["image_digest"] = "sha256:" + "f" * 64
    with pytest.raises(ValueError, match="owned_source_job_mismatch"):
        acquire(changed, dest, lambda: None)
    assert pulls == [(IMAGE_CONFIG, IMAGE_MANIFEST, "BoneManTGRM/NICO", dest)]


def test_owned_native_receipt_binds_worker_downloads_and_hosted_attempt():
    from scripts.qualify_owned_requester_native import _fixed_target_membership, _receipt_identity

    run, release = "comprun_5251" + "1" * 28, "a" * 40
    binding = {"assessment_run_id": run, "application_sha": release, "source_sha": FIXTURE_COMMIT}
    worker = dict(binding, worker_receipt_sha256="1" * 64, compiler_sha256="2" * 64,
                  baseline_sha256="3" * 64, runtime_sha256="4" * 64)
    worker.update(worker_job_id="workerjob_" + "5" * 64, compilation_database_sha256="6" * 64,
                  target_membership_sha256=sha256(canonical_bytes(_fixed_target_membership("cpp-only"))).hexdigest())
    pdfs = {"en": b"%PDF-owned-en", "es-MX": b"%PDF-owned-es"}
    environment = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "BoneManTGRM/NICO", "GITHUB_SHA": release,
                   "GITHUB_RUN_ID": "11", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_EVENT_NAME": "workflow_dispatch",
                   "GITHUB_REF": "refs/heads/qualification/owned-requester-evidence"}
    def receipt(evidence=worker, editions=pdfs, env=environment):
        return _receipt_identity(run, release, evidence, editions, positive=True, environ=env)

    result = receipt()
    assert result["actions"] == {"run_id": "11", "attempt": "2"}
    assert result["assessment_run_id"] == run and result["application_sha"] == release
    assert result["owned_fixture_commit"] == FIXTURE_COMMIT and result["owned_fixture_tree"] == FIXTURE_TREE
    assert result["pdf_sha256"] == {locale: sha256(raw).hexdigest() for locale, raw in pdfs.items()}
    assert result["worker_evidence"] == {**{key: worker[key] for key in worker if key not in binding},
                                         "image_manifest": IMAGE_MANIFEST, "image_config": IMAGE_CONFIG}
    for key, wrong in (("assessment_run_id", "comprun_5251" + "2" * 28), ("source_sha", "b" * 40),
                       ("application_sha", "b" * 40), ("runtime_sha256", "bad"), ("raw_log", "private"),
                       ("worker_job_id", "unvetted output"), ("target_membership_sha256", "0" * 64)):
        with pytest.raises(ValueError):
            receipt(evidence=dict(worker, **{key: wrong}))
    for key, wrong in (("GITHUB_SHA", "b" * 40), ("GITHUB_RUN_ATTEMPT", "0"), ("GITHUB_REF", "refs/heads/main")):
        with pytest.raises(ValueError):
            receipt(env=dict(environment, **{key: wrong}))
    with pytest.raises(ValueError):
        receipt(editions={"en": pdfs["en"]})
    with pytest.raises(ValueError):
        receipt(editions=dict(pdfs, en=b"raw report content"))
    with pytest.raises(ValueError):
        receipt(editions=dict(pdfs, en=pdfs["es-MX"]))
    missing = _receipt_identity(run, release, None, {}, positive=False, environ={})
    assert missing["worker_evidence"] is None and missing["pdf_sha256"] == {} and missing["actions"] is None


def test_owned_requester_rejects_unknown_fixture_before_materialization(tmp_path):
    with pytest.raises(ValueError, match="owned_source_variant_invalid"):
        owned_source(tmp_path, IMAGE_CONFIG, variant="external")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("variant, languages", [("c-only", {"C"}), ("mixed", {"C", "CXX"})])
def test_owned_controls_register_one_instrumented_executable_without_running_it(tmp_path, variant, languages):
    from nico.assessment_cpp_ctest_sanitizers import instrumentation_flags
    from nico.assessment_cpp_native_tests import sanitizer_symbols

    tools = {tool: shutil.which(tool) for tool in ("cmake", "ctest", "gcc", "g++", "make", "nm")}
    if sys.platform != "linux" or not all(tools.values()):
        pytest.skip("Linux CMake, CTest, GNU compilers, Make and nm are required for build-only controls")
    owned_source(tmp_path, IMAGE_CONFIG, variant=variant)
    source = tmp_path / "owned-cmake-source"
    units = {"helper.c", "main.cpp" if variant == "mixed" else "main.c"}
    assert (source / "unbuilt_sample.c").is_file()
    env = {"PATH": os.defpath, "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "LANG": "C"}

    def run(argv):
        return subprocess.run(argv, env=env, cwd=tmp_path, check=True, capture_output=True, timeout=30).stdout

    for configuration in ("baseline", "address", "undefined"):
        build = tmp_path / configuration
        query = build / ".cmake/api/v1/query"
        query.mkdir(parents=True)
        (query / "codemodel-v2").touch()
        flags = [] if configuration == "baseline" else instrumentation_flags(configuration)
        configure = [tools["cmake"], "-S", source, "-B", build, "-G", "Unix Makefiles",
                     "-DBUILD_TESTS=ON", "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                     "-DCMAKE_C_COMPILER=" + tools["gcc"], "-DCMAKE_C_FLAGS=" + " ".join(flags)]
        if "CXX" in languages:
            configure.extend(("-DCMAKE_CXX_COMPILER=" + tools["g++"], "-DCMAKE_CXX_FLAGS=" + " ".join(flags)))
        if flags:
            configure.append("-DCMAKE_EXE_LINKER_FLAGS=-fsanitize=" + configuration + " -no-pie")
        run(configure)
        run([tools["cmake"], "--build", build, "--target", "control", "--parallel", "1"])
        reply = build / ".cmake/api/v1/reply"
        index = json.loads(next(reply.glob("index-*.json")).read_bytes())
        model = json.loads((reply / index["reply"]["codemodel-v2"]["jsonFile"]).read_bytes())
        target, = model["configurations"][0]["targets"]
        target = json.loads((reply / target["jsonFile"]).read_bytes())
        assert target["type"] == "EXECUTABLE" and target["name"] == "control"
        assert {row["path"] for row in target["sources"] if "compileGroupIndex" in row} == units
        assert {row["language"] for row in target["compileGroups"]} == languages
        commands = json.loads((build / "compile_commands.json").read_bytes())
        assert {Path(row["file"]).name for row in commands} == units
        for row in commands:
            assert all(flag in shlex.split(row["command"]) for flag in flags)
        discovered = json.loads(run([tools["ctest"], "--test-dir", build, "--show-only=json-v1"]))
        case, = discovered["tests"]
        assert case["name"] == "owned_control" and case["command"] == [str(build / "control")]
        if flags:
            symbols = run([tools["nm"], "-D", "--undefined-only", build / "control"])
            assert sanitizer_symbols(symbols, configuration)


@pytest.mark.parametrize(("variant", "gcc", "gxx"), [("c-only", 1, 0), ("cpp-only", 0, 2), ("mixed", 1, 1)])
def test_owned_receipt_binds_selected_source_and_verified_compiler_scope(variant, gcc, gxx):
    from scripts.owned_requester_cpp_source import FIXTURES
    from scripts.qualify_owned_requester_native import _fixed_target_membership, _receipt_identity, _verify_compiled_languages

    fixture = FIXTURES[variant]
    run, release = "comprun_5251" + "1" * 28, "a" * 40
    worker = {"assessment_run_id": run, "application_sha": release, "source_sha": fixture.commit,
              "worker_receipt_sha256": "1" * 64, "compiler_sha256": "2" * 64,
              "baseline_sha256": "3" * 64, "runtime_sha256": "4" * 64}
    editions = {"en": b"%PDF-owned-en", "es-MX": b"%PDF-owned-es"}
    worker.update(worker_job_id="workerjob_" + "5" * 64, compilation_database_sha256="6" * 64,
                  target_membership_sha256=sha256(canonical_bytes(_fixed_target_membership(variant))).hexdigest())
    result = _receipt_identity(run, release, worker, editions, positive=True, environ={}, variant=variant)
    assert (result["owned_fixture_commit"], result["owned_fixture_tree"]) == (fixture.commit, fixture.tree)
    other_commit = next(value.commit for value in FIXTURES.values() if value.commit != fixture.commit)
    with pytest.raises(ValueError, match="owned_requester_worker_binding_invalid"):
        _receipt_identity(run, release, dict(worker, source_sha=other_commit), editions,
                          positive=True, environ={}, variant=variant)
    scope = {"gcc_invocations": gcc, "gxx_invocations": gxx,
             "required_contexts": gcc + gxx, "checked_contexts": gcc + gxx}
    _verify_compiled_languages(variant, scope)
    for change in ({"checked_contexts": 0}, {"required_contexts": True}, {"gcc_invocations": True}, {"gxx_invocations": gxx + 1}):
        with pytest.raises(ValueError, match="owned_fixture_compiler_scope_mismatch"):
            _verify_compiled_languages(variant, scope | change)

@pytest.mark.parametrize("variant", ["c-only", "cpp-only", "mixed"])
def test_frozen_hosted_targets_reject_wrong_unit_target_or_driver(variant):
    from scripts.qualify_owned_requester_native import _fixed_target_membership, _verify_target_membership

    rows = []
    sources = {}
    for target, unit in _fixed_target_membership(variant):
        generated = unit.startswith("generated/")
        path = ("/work/build/" if generated else "/work/source/") + unit
        if not generated:
            sources[unit] = "1" * 64
        obj = f"CMakeFiles/{target}.dir/{unit}.o"
        driver = "/usr/local/bin/gcc" if unit.endswith(".c") else "/usr/local/bin/g++"
        rows.append(dict(directory="/work/build", file=path, arguments=[driver, "-o", obj, "-c", path]))
    assert _verify_target_membership(variant, canonical_bytes(rows), sources) == sha256(
        canonical_bytes(_fixed_target_membership(variant))).hexdigest()
    for change in ("driver", "target", "substituted-source", "omitted-context"):
        altered = deepcopy(rows)
        if change == "driver":
            altered[0]["arguments"][0] = ("/usr/local/bin/g++" if altered[0]["arguments"][0].endswith("gcc")
                                          else "/usr/local/bin/gcc")
        elif change == "target":
            altered[0]["arguments"][2] = altered[0]["arguments"][2].replace(".dir/", "x.dir/")
        elif change == "substituted-source":
            sources["unbuilt_sample.c"] = "2" * 64
            row = altered[0]
            row["file"] = "/work/source/unbuilt_sample.c"
            row["arguments"] = ["/usr/local/bin/gcc", "-o", "CMakeFiles/control.dir/unbuilt_sample.c.o", "-c", row["file"]]
        else:
            altered.pop()
        with pytest.raises(ValueError, match="owned_fixture_"):
            _verify_target_membership(variant, canonical_bytes(altered), sources)


def test_owned_control_reads_bound_compilation_database_before_printing_any_worker_identity(monkeypatch):
    import gzip
    from types import SimpleNamespace
    from nico import scanner_raw_artifact_storage_v1 as artifacts
    from nico.storage import STORE
    from scripts.qualify_owned_requester_native import _read_target_membership

    fixture = FIXTURES["c-only"]
    identity = JobIdentity("owner", "project", "assessment", "scan", FORM["repository"],
                           fixture.commit, "a" * 64, "b" * 40)
    hashes = {"helper.c": "c" * 64, "main.c": "d" * 64}
    db_rows = []
    for path in hashes:
        source = "/work/source/" + path
        db_rows.append({"directory": "/work/build", "file": source,
                        "arguments": ["/usr/local/bin/gcc", "-o", f"CMakeFiles/control.dir/{path}.o", "-c", source]})
    raw = canonical_bytes(db_rows)
    digest = sha256(raw).hexdigest()
    compressed = gzip.compress(raw, mtime=0)
    key = "project-compilation-database"
    reference = {"key": key, "storage_backend": "postgres", "artifact_id": "scanartifact_ownedcontrol",
                 "retained_bytes": len(raw), "sha256": digest, "gzip_bytes": len(compressed),
                 "gzip_sha256": sha256(compressed).hexdigest()}
    provenance = {"identity": asdict(identity), "job_id": identity.job_id, "native_artifacts": {key: reference},
                  "provisioning": {"tree_sha": fixture.tree, "population_sha256": fixture.population,
                                   "image_config_id": IMAGE_CONFIG, "image_manifest": IMAGE_MANIFEST}}
    record = {"worker_provenance": provenance, "cpp_build_evidence": {"compilation_scope": {"database_sha256": digest}}}
    binding = dict(run_id=identity.run_id, scan_id=identity.scan_id, customer_id=identity.customer_id,
                   project_id=identity.project_id, repository=identity.repository_id, commit_sha=identity.revision,
                   scanner_name="cppcheck:" + key)
    stored = {"binding": binding, "sha256": digest, "gzip_sha256": reference["gzip_sha256"],
              "compressed_bytes": len(compressed), "compressed": compressed}
    def get(artifact_id, limit):
        assert artifact_id == reference["artifact_id"] and limit >= len(compressed)
        return stored
    monkeypatch.setattr(artifacts, "ScannerArtifactStore", lambda connect: SimpleNamespace(get=get))
    monkeypatch.setattr(STORE, "adapter", SimpleNamespace(_connect=None))
    result = {"receipt": {"target_hashes": hashes}}
    positive = _read_target_membership("c-only", record, result)
    assert positive["worker_job_id"] == identity.job_id and positive["compilation_database_sha256"] == digest
    for key, bad in (("image_config_id", "sha256:" + "0"*64), ("image_manifest", "arbitrary"),
                     ("tree_sha", "0"*40), ("population_sha256", "0"*64)):
        wrong = deepcopy(record)
        wrong["worker_provenance"]["provisioning"][key] = bad
        with pytest.raises(ValueError, match="owned_fixture_provisioning_mismatch"):
            _read_target_membership("c-only", wrong, result)
    stored["binding"] = dict(binding, run_id="another-assessment")
    with pytest.raises(ValueError, match="worker_configure_first_artifact_binding_invalid"):
        _read_target_membership("c-only", record, result)


@pytest.mark.parametrize("defect", ["permissive", "other-denial", "already-invalid", "wrong-source"])
def test_mismatch_control_requires_a_passing_original_and_the_specific_real_denial(tmp_path, defect):
    from fastapi import HTTPException
    from scripts.qualify_owned_requester_native import _observe_native_authorization

    run = "comprun_5251" + "7" * 28
    commit = FIXTURES["mixed"].commit
    binding = {"run_id": run, "revision": commit if defect != "wrong-source" else FIXTURES["c-only"].commit}
    row = {"run_id": run, "commit_sha": commit, "worker_provenance": {"identity": binding}}
    record = {"identity": {"run_id": run, "commit_sha": commit}, "stage_results": {
        "dependency_security_static_analysis": {"scanner_execution_records": [row]}}}
    before = deepcopy(record)
    def authorize(candidate, payload):
        if defect == "already-invalid":
            raise HTTPException(409, detail={"code": "automated_delivery_cpp_native_evidence_incomplete"})
        if defect == "other-denial" and candidate != record:
            raise HTTPException(409, detail={"code": "another_gate"})

    observe = _observe_native_authorization(tmp_path, "mixed", missing=False, authorize=authorize)
    with pytest.raises((HTTPException, AssertionError)):
        observe(record, {})
    assert record == before
    assert not (tmp_path / f"mismatch-denied-{run}").exists()
    assert (tmp_path / f"denial-control-failed-{run}").exists() == (defect == "permissive")


def test_qualification_rejects_uncommitted_tracked_inputs(tmp_path, monkeypatch):
    from scripts.qualify_owned_requester_native import _application_identity

    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    tracked = tmp_path / "fixture"
    tracked.write_text("pinned")
    subprocess.run(["git", "add", "fixture"], check=True)
    subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-qm", "Fixture"], check=True)
    revision = _application_identity()
    assert len(revision) == 2 and len(set(revision)) == 2
    tracked.write_text("changed")
    with pytest.raises(subprocess.CalledProcessError):
        _application_identity()
    subprocess.run(["git", "add", "fixture"], check=True)
    with pytest.raises(subprocess.CalledProcessError):
        _application_identity()
