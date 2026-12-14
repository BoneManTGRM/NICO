"""Exercise the ordinary requester with one frozen NICO CMake fixture on disposable services."""
from contextlib import ExitStack, closing
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPMessage
from io import BytesIO
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import traceback
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

import httpx
from pypdf import PdfReader

from nico.self_serve_candidate.oauth_state import TOKEN
from nico.self_serve_candidate.run_identity import is_requester_run_id
from scripts import requester_mounted_webkit_proof as mounted
from scripts.owned_native_frontend import start_requester_fixture
from scripts.owned_requester_cpp_source import FIXTURES, IMAGE_CONFIG, IMAGE_MANIFEST, fixture_release_settings, owned_source
from scripts.qualify_cppcheck_worker_control import consume_control

DATABASE = "postgresql://nico:nico@127.0.0.1:5432/nico"
ROUTE = "/requester/self-serve/"


_EVIDENCE_DIGESTS = ("worker_receipt_sha256", "compiler_sha256", "baseline_sha256", "runtime_sha256",
                     "compilation_database_sha256", "target_membership_sha256")

_FAILURE_CODES = frozenset({
    "AssertionError", "KeyError", "TypeError", "ValueError", "WorkerError",
    "worker_http_rejected", "worker_transport_unavailable", "worker_local_deadline",
    "worker_response_deadline", "worker_local_lease_expired", "worker_terminal_binding_invalid",
    "worker_artifact_reference_invalid", "worker_native_failure_evidence_missing",
})


def _worker_failure_marker(error):
    root = Path(__file__).resolve().parents[1]
    locations = []
    for frame in traceback.extract_tb(error.__traceback__):
        path = Path(frame.filename).resolve()
        if path.parent in (root / "scripts", root / "nico"):
            locations.append(f"{path.name}:{frame.lineno}")
    code = str(error) if str(error) in _FAILURE_CODES else type(error).__name__
    return " ".join([code if code in _FAILURE_CODES else "WorkerError", *locations[-4:]])


class OwnedWorkerFailure(Exception):
    def __init__(self, run, marker):
        # Only our frozen controller source locations and known codes may reach Actions.
        root = Path(__file__).resolve().parents[1]
        fields = marker.split()
        valid = is_requester_run_id(run) and 1 <= len(fields) <= 5 and fields[0] in _FAILURE_CODES
        for field in fields[1:]:
            match = re.fullmatch(r"([a-z][a-z0-9_]{0,110}\.py):[1-9][0-9]{0,5}", field)
            valid = valid and match and any((root / area / match[1]).is_file() for area in ("nico", "scripts"))
        super().__init__(f"{run} {' '.join(fields)}" if valid else "details unavailable")


def _verify_compiled_languages(variant, scope):
    drivers = (scope["gcc_invocations"], scope["gxx_invocations"])
    expected = {"cpp-only": (False, True), "c-only": (True, False), "mixed": (True, True)}[variant]
    required, checked = scope["required_contexts"], scope["checked_contexts"]
    if (any(type(count) is not int or count < 0 for count in (*drivers, required, checked))
            or tuple(count > 0 for count in drivers) != expected or sum(drivers) != required or checked != required):
        raise ValueError("owned_fixture_compiler_scope_mismatch")


def _fixed_target_membership(variant):
    # Each pair is the actual CMake target and the source path from its frozen tree/build.
    if variant == "cpp-only":
        return [("first", "repeated.cpp"), ("generated", "generated/generated.cpp"),
                ("owned", "main.cpp"), ("second", "repeated.cpp")]
    return [("control", "helper.c"), ("control", "main.cpp" if variant == "mixed" else "main.c")]


def _verify_target_membership(variant, raw_database, source_hashes):
    from nico.assessment_cpp_full_project import _database
    from nico.assessment_worker_receipts import canonical_bytes

    contexts = _database(raw_database, None, "/work/build", nested=True, source_targets=source_hashes)
    actual = []
    for row in contexts["contexts"]:
        driver = row["arguments"][0]
        if driver != ("/usr/local/bin/gcc" if row["path"].endswith(".c") else "/usr/local/bin/g++"):
            raise ValueError("owned_fixture_compiler_driver_mismatch")
        match = re.fullmatch(r"/work/build/CMakeFiles/([a-z]+)\.dir/" + re.escape(row["path"]) + r"\.o", row["output_path"])
        if not match or row["origin"] != ("generated" if row["path"] == "generated/generated.cpp" else "original"):
            raise ValueError("owned_fixture_target_membership_mismatch")
        actual.append((match[1], row["path"]))
    if sorted(actual) != _fixed_target_membership(variant):
        raise ValueError("owned_fixture_target_membership_mismatch")
    return sha256(canonical_bytes(sorted(actual))).hexdigest()


def _read_target_membership(variant, row, result):
    from nico.assessment_cpp_configure_first_projection import _read_artifact
    from nico.assessment_worker_jobs import JobIdentity
    from nico.scanner_raw_artifact_storage_v1 import ScannerArtifactStore
    from nico.storage import STORE

    provenance = row["worker_provenance"]
    identity = JobIdentity(**provenance["identity"])
    provision = provenance["provisioning"]
    if (identity.job_id != provenance["job_id"] or provision["image_manifest"] != IMAGE_MANIFEST
            or provision["image_config_id"] != IMAGE_CONFIG or provision["tree_sha"] != FIXTURES[variant].tree
            or provision["population_sha256"] != FIXTURES[variant].population):
        raise ValueError("owned_fixture_provisioning_mismatch")
    key = "project-compilation-database"
    raw = _read_artifact(ScannerArtifactStore(STORE.adapter._connect), identity, provenance["native_artifacts"][key], key)
    actual_sha = sha256(raw).hexdigest()
    if actual_sha != row["cpp_build_evidence"]["compilation_scope"]["database_sha256"]:
        raise ValueError("owned_fixture_database_mismatch")
    return {"compilation_database_sha256": actual_sha, "worker_job_id": identity.job_id,
            "target_membership_sha256": _verify_target_membership(variant, raw, result["receipt"]["target_hashes"])}


def _receipt_identity(run, release, worker, pdfs, *, positive, environ, variant="cpp-only"):
    fixture = FIXTURES[variant]
    if not is_requester_run_id(run) or re.fullmatch(r"[0-9a-f]{40}", release) is None:
        raise ValueError("owned_requester_receipt_identity_invalid")
    actions = None
    if environ.get("GITHUB_ACTIONS") == "true":
        run_id = environ.get("GITHUB_RUN_ID", "")
        attempt = environ.get("GITHUB_RUN_ATTEMPT", "")
        if (environ.get("GITHUB_REPOSITORY") != "BoneManTGRM/NICO" or environ.get("GITHUB_SHA") != release
                or environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
                or environ.get("GITHUB_REF") != "refs/heads/qualification/owned-requester-evidence"
                or not all(re.fullmatch(r"[1-9][0-9]{0,19}", value) for value in (run_id, attempt))):
            raise ValueError("owned_requester_actions_identity_invalid")
        actions = {"run_id": run_id, "attempt": attempt}
    if set(pdfs) != ({"en", "es-MX"} if positive else set()):
        raise ValueError("owned_requester_pdf_population_invalid")
    if any(not isinstance(raw, bytes) or not raw.startswith(b"%PDF-") for raw in pdfs.values()):
        raise ValueError("owned_requester_pdf_invalid")
    pdf_digests = {locale: sha256(raw).hexdigest() for locale, raw in pdfs.items()}
    if len(set(pdf_digests.values())) != len(pdfs):
        raise ValueError("owned_requester_pdf_editions_identical")
    evidence = None
    if positive:
        binding = {"assessment_run_id": run, "application_sha": release, "source_sha": fixture.commit}
        if (not isinstance(worker, dict) or set(worker) != set(binding).union(_EVIDENCE_DIGESTS, {"worker_job_id"})
                or any(worker[key] != value for key, value in binding.items())
                or not isinstance(worker["worker_job_id"], str) or not re.fullmatch(r"workerjob_[0-9a-f]{64}", worker["worker_job_id"])
                or any(not isinstance(worker[key], str) or re.fullmatch(r"[0-9a-f]{64}", worker[key]) is None
                       for key in _EVIDENCE_DIGESTS)):
            raise ValueError("owned_requester_worker_binding_invalid")
        from nico.assessment_worker_receipts import canonical_bytes

        if worker["target_membership_sha256"] != sha256(canonical_bytes(_fixed_target_membership(variant))).hexdigest():
            raise ValueError("owned_fixture_target_membership_mismatch")
        evidence = {key: worker[key] for key in (*_EVIDENCE_DIGESTS, "worker_job_id")}
        evidence.update(image_manifest=IMAGE_MANIFEST, image_config=IMAGE_CONFIG)
    elif worker is not None:
        raise ValueError("owned_requester_unexpected_worker")
    return {"schema": "nico.owned-requester-native-proof.v4", "assessment_run_id": run, "application_sha": release,
            "owned_fixture_commit": fixture.commit, "owned_fixture_tree": fixture.tree, "actions": actions,
            "worker_evidence": evidence, "pdf_sha256": pdf_digests}


def _observe_native_authorization(root, variant, *, missing, authorize):
    from fastapi import HTTPException

    expected = FIXTURES[variant].commit
    other = next(fixture.commit for fixture in FIXTURES.values() if fixture.commit != expected)

    def observe(record, payload, *, pilot=False):
        assert not pilot
        run = record["identity"]["run_id"]
        assert is_requester_run_id(run) and record["identity"]["commit_sha"] == expected
        if not missing:
            # Prove that the unmodified real worker evidence passes this same gate
            # before withholding the row or changing one binding in the issuer's input copy.
            authorize(record, payload)
            if (root / "restore-verified-evidence").exists():
                return
            stages = record["stage_results"]
            static = stages["dependency_security_static_analysis"]
            row, = static["scanner_execution_records"]
            proof = row["worker_provenance"]
            binding = proof["identity"]
            assert row["run_id"] == binding["run_id"] == run
            assert row["commit_sha"] == binding["revision"] == expected
            if (root / "test-missing-evidence").exists():
                # Keep the authenticated worker and its completed scan unchanged.
                # Remove only the retained result from this issuer input.
                marker = "missing-row-denied"
                rows = []
            else:
                changed_binding = dict(binding)
                if (root / "test-wrong-run").exists():
                    marker = "wrong-run-denied"
                    changed_binding["run_id"] = run[:-1] + ("1" if run[-1] == "0" else "0")
                    assert is_requester_run_id(changed_binding["run_id"]) and changed_binding["run_id"] != run
                else:
                    marker = "mismatch-denied"
                    changed_binding["revision"] = other
                rows = [{**row, "worker_provenance": {**proof, "identity": changed_binding}}]
            record = {**record, "stage_results": {**stages, "dependency_security_static_analysis": {
                **static, "scanner_execution_records": rows}}}
        else:
            marker = "native-denied"

        try:
            authorize(record, payload)
        except HTTPException as exc:
            if (exc.status_code == 409 and isinstance(exc.detail, dict)
                    and exc.detail.get("code") == "automated_delivery_cpp_native_evidence_incomplete"):
                # One private marker per observed run, only after the real denial.
                (root / f"{marker}-{run}").touch()
            raise
        (root / f"denial-control-failed-{run}").touch()
        raise AssertionError("owned native evidence denial control unexpectedly passed")

    return observe


def _denied_pair(client, db, run, *, missing=False):
    status = client.post(ROUTE + "progress", json={"run_id": run})
    assert status.status_code == 200 and status.json()["status"] == "completed"
    progress = status.json()
    assert progress["run_id"] == run and progress["available_locales"] == []
    assert 0 < progress["completed_stages"] == progress["total_stages"]
    if missing:
        assert progress.get("delivery_notice") == "native_build_unverified"
    for locale in ("en", "es-MX"):
        assert client.post(ROUTE + "download", json={"run_id": run, "locale": locale}).status_code == 404
    counts = {
        "retained_editions": db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone()[0],
        "grants": db.execute("SELECT COUNT(*) FROM nico_self_serve_report_grants").fetchone()[0],
        "renders": db.execute("SELECT COUNT(*) FROM fixture_renders").fetchone()[0],
    }
    assert all(value == 0 for value in counts.values())
    return counts


def _backend(root, port, image, variant="cpp-only"):
    from nico import comprehensive_api_routes as ordinary

    fixture = FIXTURES[variant]
    release = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    contract, acquire, paths = owned_source(root, IMAGE_CONFIG, variant=variant, release=release)
    # Only in the disposable fixture child process. Never enable dispatch.
    os.environ["NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED"] = "0"
    os.environ["NICO_RELEASE_COMMIT_SHA"] = release
    os.environ.update(fixture_release_settings(release, IMAGE_CONFIG))
    ordinary.require_automated_delivery_authorization = _observe_native_authorization(
        root, variant, missing=image == "missing", authorize=ordinary.require_automated_delivery_authorization,
    )

    def native(identity, reservation):
        scope = {name: identity[name] for name in ("customer_id", "project_id", "run_id", "repository")}
        binding = reservation["payload"]["requester_binding"]
        assert (is_requester_run_id(scope["run_id"]) and reservation["status"] == "accepted"
                and reservation["run_id"] == scope["run_id"]
                and identity["commit_sha"] == reservation["accepted_commit_sha"] == binding["source_commit"] == fixture.commit
                and scope["repository"] == mounted.FORM["repository"] and binding["actor_id"] == mounted.OWNER
                and binding["repository_id"] == mounted.REPOSITORY
                and scope["customer_id"] == f"github-user-{mounted.OWNER}"
                and scope["project_id"] == f"github-repository-{mounted.REPOSITORY}")
        # Hold this fixture's background work while the requester refreshes and
        # resumes. The ordinary dispatcher and its real per-run lock stay active.
        deadline = monotonic() + 30
        while not (root / "requester-resumed").is_file():
            if monotonic() >= deadline:
                raise AssertionError("requester did not resume the in-flight assessment")
            sleep(.05)
        row = None
        source_tree = fixture.tree
        def fixture_claim(run_id, repository, commit_sha, customer_id, project_id):
            return (run_id == scope["run_id"] and repository == scope["repository"] and commit_sha == fixture.commit
                    and customer_id == scope["customer_id"] and project_id == scope["project_id"]
                    and not (root / "revoke-synthetic-owner").exists())

        if image == "missing":
            from nico.storage import PostgresAdapter
            from scripts.owned_requester_lease_control import disposable_database, expire_owned_fixture

            # This one-attempt job loses its lease before it has published any artifacts.
            # The ordinary issuer must then withhold both editions for this same run.
            try:
                adapter = PostgresAdapter(disposable_database(os.environ))
                expired = expire_owned_fixture(adapter, scope, contract, fixture.commit, release, authorized=fixture_claim)
            except Exception:
                (root / "lease-control-failed").touch()
                raise
            (root / "expired-lease.json").write_text(json.dumps(expired))
        else:
            proof = {}

            try:
                receipt = consume_control(contract, None, fixture.tree, fixture.commit, release, proof,
                                          requester_scope=scope, acquire=acquire, requester_claim_check=fixture_claim)
                row = proof["published_scanner_record"]
                assert all(row.get(field) == value for field, value in scope.items())
                assert row["commit_sha"] == fixture.commit and row["raw_artifact_sha256"] == receipt["receipt_sha256"]
                assert row["completed"] is True and row["findings"] == []
                _verify_compiled_languages(variant, row["cpp_build_evidence"]["compilation_scope"])
                membership = _read_target_membership(variant, row, receipt)
                assert membership["worker_job_id"] == proof["consumer_proof"]["job_id"]
                assert proof["consumer_proof"]["claim_attempts"] == 1
                from nico.assessment_worker_jobs import WORKFLOW
                from nico.storage import STORE
                with STORE.adapter._connect() as db:
                    count = db.execute("""
                        SELECT COUNT(*) AS n FROM client_jobs
                        WHERE customer_id=%s AND project_id=%s AND payload->>'workflow'=%s
                        AND payload->'identity'->>'run_id'=%s
                    """, (scope["customer_id"], scope["project_id"], WORKFLOW, scope["run_id"])).fetchone()["n"]
                assert count == 1
            except Exception as exc:
                temporary = root / "native-failure.tmp"
                temporary.write_text(_worker_failure_marker(exc))
                temporary.replace(root / "native-failure")
                raise
            provenance = row["worker_provenance"]
            binding = provenance["identity"]
            summary = {**membership, "assessment_run_id": binding["run_id"], "application_sha": binding["release_revision"],
                       "source_sha": binding["revision"], "worker_receipt_sha256": receipt["receipt_sha256"]}
            for kind in ("compiler", "baseline", "runtime"):
                summary[kind + "_sha256"] = provenance["native_artifacts"]["project-" + kind + "-evidence"]["sha256"]
            temporary = root / "worker-confirmed.tmp"
            source_tree = provenance["provisioning"]["tree_sha"]
            temporary.write_text(json.dumps({"source_tree": source_tree, "worker": summary}))
            temporary.replace(root / "worker-confirmed")
        return {"tree": source_tree, "paths": paths, "scanner": row}

    mounted._backend(root, port, owned_native_scan=native)


def _check_response_cookies(response, *expected):
    # Preserve individual Set-Cookie fields for the mounted fixture's wire checks.
    headers = HTTPMessage()
    values = response.headers.get_list("set-cookie")
    assert len(values) == len(expected)
    for value in values:
        headers["Set-Cookie"] = value
    for name, age, site in expected:
        mounted._wire_cookie(headers, name, age=age, same_site=site)


def _direct_return(client, step, form, actor):
    if (client.base_url != httpx.URL(mounted._ORIGIN + "/") or client.follow_redirects
            or len(client.cookies.jar)):
        raise ValueError("fresh_two_origin_requester_client_required")
    assert actor in ("owner", "colleague") and step in ("sign-in", "recover")
    assert form["locale"] in ("en", "es-MX")
    prepared = client.post(ROUTE + step, json=form)
    assert prepared.status_code == 200
    launch = prepared.json()
    assert set(launch) == {"protocol", "action", "launch"} and launch["protocol"] == "direct-return-v1"
    assert launch["action"] == mounted._BACKEND + mounted._START and TOKEN.fullmatch(launch["launch"])
    _check_response_cookies(prepared, (mounted._COMPLETION_COOKIE, 300, "lax"))

    started = client.post(mounted._BACKEND + mounted._START, data={"launch": launch["launch"]},
                          headers={"Origin": mounted._ORIGIN, "Sec-Fetch-Site": "cross-site"})
    assert started.status_code == 303
    _check_response_cookies(started, (mounted._OAUTH_COOKIE, 300, "lax"))
    provider = urlsplit(started.headers["location"])
    assert (provider.scheme, provider.netloc, provider.path, provider.fragment) == (
        "https", "github.com", "/login/oauth/authorize", "")
    query = parse_qs(provider.query, strict_parsing=True, keep_blank_values=True, max_num_fields=5)
    assert set(query) == {"client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method"}
    assert query["client_id"] == ["fixture_id"] and query["redirect_uri"] == [mounted._BACKEND + mounted._CALLBACK]
    assert query["code_challenge_method"] == ["S256"]
    for field in ("state", "code_challenge"):
        assert len(query[field]) == 1 and TOKEN.fullmatch(query[field][0])

    # The owned backend exchanges the synthetic code. Never visit the provider URL.
    navigation = client.build_request("GET", mounted._BACKEND + mounted._CALLBACK,
                                      params={"code": actor, "state": query["state"][0]})
    navigation.headers.pop("Origin", None)
    navigation.headers["Sec-Fetch-Site"] = "cross-site"
    returned = client.send(navigation)
    assert returned.status_code == 303 and returned.headers["location"] == mounted._ORIGIN + mounted._COMPLETE
    assert returned.headers["referrer-policy"] == "no-referrer"
    _check_response_cookies(returned, (mounted._OAUTH_COOKIE, 0, "lax"))

    completed = client.get(mounted._COMPLETE)
    path = "/es/requester/assessment" if form["locale"] == "es-MX" else "/requester/assessment"
    assert completed.status_code == 303 and completed.headers["location"] == path
    session = mounted._receipt_name(True)
    _check_response_cookies(completed, (mounted._COMPLETION_COOKIE, 0, "lax"), (session, 120, "strict"))
    assert [(c.domain, c.domain_specified, c.name) for c in client.cookies.jar] == [
        (urlsplit(mounted._ORIGIN).hostname, False, session)]


def _session(client, actor):
    _direct_return(client, "sign-in", mounted.FORM, actor)
    response = client.get(mounted._PREFILL)
    assert response.status_code == 200
    prefill = response.json()
    assert {key: prefill[key] for key in mounted.FORM} == mounted.FORM
    return prefill


def _restore(client, run, locale):
    assert is_requester_run_id(run)
    _direct_return(client, "recover", {"action": "resume", "run_id": run, "locale": locale}, "owner")
    restored = client.get(mounted._PREFILL)
    assert restored.status_code == 200
    assert (restored.json()["run_id"], restored.json()["locale"]) == (run, locale)


def _submit_and_resume(owner, resumed_owner, form, root):
    body = {key: form[key] for key in ("handoff_id", "locale", "terms_shown")}
    start = Barrier(2, timeout=10)

    def submit():
        start.wait()
        return owner.post(mounted._ACCEPT, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(submit) for _ in range(2)]
        first, duplicate = [task.result(timeout=20) for task in requests]
    assert first.status_code == duplicate.status_code == 200
    receipt = first.json()
    assert duplicate.json() == receipt
    run = receipt["run_id"]
    assert is_requester_run_id(run) and form["request_run_id"] == run

    retry = owner.post(mounted._ACCEPT, json=body)
    assert retry.status_code == 200 and retry.json() == receipt
    refreshed = owner.get(mounted._PREFILL)
    assert refreshed.status_code == 200 and refreshed.json()["run_id"] == run
    # Confirm that the ordinary background dispatcher has actually started.
    # The native fixture holds it open until this fresh session is restored.
    deadline = monotonic() + 10
    with closing(sqlite3.connect(f"file:{root / 'synthetic.sqlite'}?mode=ro", uri=True)) as db:
        while not db.execute("SELECT 1 FROM fixture_jobs WHERE run_id=?", (run,)).fetchone():
            mounted._require_fixture_worker(root, run)
            if monotonic() >= deadline:
                raise AssertionError("ordinary dispatcher did not start the accepted assessment")
            sleep(.05)
    # A newly opened client has no session. Recover using the ordinary OAuth
    # route and verify the original run while its background job is in flight.
    assert resumed_owner.post(ROUTE + "progress", json={"run_id": run}).status_code == 401
    _restore(resumed_owner, run, form["locale"])
    progress = resumed_owner.post(ROUTE + "progress", json={"run_id": run})
    assert progress.status_code == 200 and progress.json()["run_id"] == run
    assert progress.json()["status"] in {"queued", "running"} and progress.json()["available_locales"] == []
    return run


def _verify_repeated_download(client, run, locale, retained):
    expected_sha256 = sha256(retained).hexdigest()
    for _ in range(2):
        response = client.post(ROUTE + "download", json={"run_id": run, "locale": locale})
        cache = {value.strip().lower() for value in response.headers.get("Cache-Control", "").split(",")}
        if (response.status_code != 200 or response.content != retained or sha256(response.content).hexdigest() != expected_sha256
                or response.headers.get("Content-Type") != "application/pdf"
                or response.headers.get("Content-Language") != locale or "public" in cache or not {"private", "no-store"} <= cache):
            raise AssertionError("private retained edition readback failed")
    return response.content


def _verify_native_pdf(content, locale, run, commit):
    from nico.self_serve_candidate.issuer_worker import _verify_certificate

    _verify_certificate(content, locale=locale, run_id=run, repository=mounted.FORM["repository"], commit_sha=commit)
    pages = PdfReader(BytesIO(content)).pages
    label, next_heading = (("Approved source PDF SHA-256", "Authorization reason") if locale == "en" else
                           ("SHA-256 del PDF de origen", "Motivo de la autorización"))
    cover = [part.strip() for part in pages[0].extract_text().splitlines() if part.strip()]
    start = cover.index(label) + 1
    assert start + 1 < len(cover) and cover[start + 1] == next_heading
    source_sha = cover[start]
    assert re.fullmatch(r"[0-9a-f]{64}", source_sha)
    text = " ".join(" ".join(page.extract_text().split()) for page in list(pages)[1:])
    results = {
        "en": (
            "C/C++ project execution: build completed.",
            "Baseline native tests: executed=1/1; passed=1/1.",
            "ASan CTest: 1/1 tests passed.", "UBSan CTest: 1/1 tests passed.",
            "Isolated binary replays / address: 1/1 bound; 1/1 passed.",
            "Isolated binary replays / undefined: 1/1 bound; 1/1 passed.",
        ),
        "es-MX": (
            "Ejecución del proyecto C/C++: compilación completada.",
            "Pruebas nativas base: ejecutadas=1/1; aprobadas=1/1.",
            "ASan CTest: 1/1 pruebas aprobadas.", "UBSan CTest: 1/1 pruebas aprobadas.",
            "Repeticiones aisladas de binarios / direcciones: 1/1 vinculadas; 1/1 aprobadas.",
            "Repeticiones aisladas de binarios / comportamiento indefinido: 1/1 vinculadas; 1/1 aprobadas.",
        ),
    }
    for language, lines in results.items():
        assert all((line in text) == (language == locale) for line in lines)
    return source_sha


def _application_identity():
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], check=True)
    commit, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], text=True).splitlines()
    return commit, tree


def qualify(image, variant="cpp-only", *, enter_stage=lambda code: None):
    enter_stage(70)  # Source identity and fixture startup.
    release, tree = _application_identity()
    fixture = FIXTURES[variant]
    positive = image != "missing"
    if positive and os.environ.get("NICO_TEST_DATABASE_URL") != DATABASE:
        raise RuntimeError("requires the isolated CI fixture Postgres service")
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="nico-owned-requester-native-")))
        mounted._write_policy(root, mounted.OWNER)
        (root / "simulated-github-head").write_text(fixture.commit)
        backend_env = {"NICO_REQUESTER_GITHUB_CLIENT_ID": "fixture_id", "NICO_REQUESTER_GITHUB_CLIENT_SECRET": "fixture",
                       "NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED": "1",
                       "NICO_REQUESTER_ISSUER_POLICY_FILE": str(root / "issuer-policy.json")}
        if os.environ.get("NICO_TEST_DATABASE_URL") == DATABASE:
            backend_env["NICO_TEST_DATABASE_URL"] = DATABASE
        elif os.environ.get("NICO_OWNED_NATIVE_TEST_INSTANCE"):
            backend_env["NICO_OWNED_NATIVE_TEST_INSTANCE"] = os.environ["NICO_OWNED_NATIVE_TEST_INSTANCE"]
        client = start_requester_fixture(stack, root, release, tree, backend_env, image, variant)

        enter_stage(71)  # Initial requester sign-in and prefill.
        owner = client()
        form = _session(owner, "owner")
        enter_stage(72)  # Acceptance, duplicate acknowledgment and in-flight resume.
        run = _submit_and_resume(owner, client(), form, root)
        enter_stage(73)  # Await the actual missing-evidence denial.
        (root / "requester-resumed").touch()

        db = stack.enter_context(closing(sqlite3.connect(f"file:{root / 'synthetic.sqlite'}?mode=ro", uri=True)))
        denials = {}
        for expected_denial in (("mismatch-denied", "wrong-run-denied", "missing-row-denied")
                                if positive else ("native-denied",)):
            if expected_denial == "wrong-run-denied":
                (root / "test-wrong-run").touch()
            elif expected_denial == "missing-row-denied":
                (root / "test-missing-evidence").touch()
            observed = root / f"{expected_denial}-{run}"
            deadline = monotonic() + (300 if positive else 60)
            while not observed.exists():
                if (root / f"denial-control-failed-{run}").exists():
                    raise AssertionError("owned native evidence denial control unexpectedly passed")
                if (root / "native-failure").exists():
                    raise OwnedWorkerFailure(run, (root / "native-failure").read_text())
                try:
                    mounted._require_fixture_worker(root, run)
                except AssertionError:
                    if not positive and (root / "lease-control-failed").is_file():
                        enter_stage(74)  # Backend caught a disposable Postgres/lease check failure.
                    raise
                if monotonic() >= deadline:
                    raise AssertionError("owned qualification observation timed out")
                sleep(.2)
            # The worker wait can outlast the requester handoff. Check each denial
            # with a fresh owner session bound to the same assessment and locale.
            enter_stage(75)  # Read back the denial, both unavailable editions and zero grants/renders.
            denial_reader = client()
            _restore(denial_reader, run, form["locale"])
            denials[expected_denial] = _denied_pair(denial_reader, db, run, missing=not positive)
        enter_stage(76)  # Check retained lease evidence, ownership and the final negative receipt.
        expired = None
        worker = None
        if positive:
            confirmed = json.loads((root / "worker-confirmed").read_text())
            if confirmed["source_tree"] != fixture.tree:
                raise ValueError("owned_fixture_provisioning_mismatch")
            worker = confirmed["worker"]
            (root / "restore-verified-evidence").touch()
        else:
            expired = json.loads((root / "expired-lease.json").read_bytes())
            expired.update(denials["native-denied"])
        retained = mounted._wait_for_approved(root, run, fixture.commit) if positive else {}
        owner = client()
        _restore(owner, run, form["locale"])
        progress = owner.post(ROUTE + "progress", json={"run_id": run})
        assert progress.status_code == 200 and progress.json()["status"] == "completed"
        assert set(progress.json()["available_locales"]) == set(retained)
        assert db.execute("SELECT run_id, attempt_count, status FROM nico_comprehensive_intake_reservations").fetchall() == [
            (run, 1, "accepted")]
        assert db.execute("SELECT run_id FROM nico_comprehensive_runs").fetchall() == [(run,)]
        assert db.execute("SELECT run_id FROM fixture_jobs").fetchall() == [(run,)]
        assert db.execute("SELECT run_id FROM nico_self_serve_report_grants").fetchall() == ([(run,)] if positive else [])
        editions = db.execute("SELECT run_id, locale FROM nico_self_serve_retained_editions ORDER BY locale").fetchall()
        assert editions == [(run, locale) for locale in sorted(retained)]
        renders = db.execute("SELECT run_id, locale FROM fixture_renders ORDER BY locale").fetchall()
        assert renders == editions
        colleague = client()
        _session(colleague, "colleague")
        assert colleague.post(ROUTE + "progress", json={"run_id": run}).status_code == 404
        for locale in ("en", "es-MX"):
            body = {"run_id": run, "locale": locale}
            assert colleague.post(ROUTE + "download", json=body).status_code == 404
            if positive:
                downloaded = _verify_repeated_download(owner, run, locale, retained[locale])
                certificate_sha = _verify_native_pdf(downloaded, locale, run, fixture.commit)
                expected_sha, = db.execute(
                    "SELECT source_pdf_sha256 FROM fixture_renders WHERE run_id=? AND locale=?", (run, locale),
                ).fetchone()
                assert certificate_sha == expected_sha, "retained certificate source PDF digest mismatch"
            else:
                assert owner.post(ROUTE + "download", json=body).status_code == 404
        (root / "revoke-synthetic-owner").touch()
        assert owner.post(ROUTE + "progress", json={"run_id": run}).status_code == 404
        for locale in ("en", "es-MX"):
            assert owner.post(ROUTE + "download", json={"run_id": run, "locale": locale}).status_code == 404
        mounted._require_fixture_worker(root, run)
        assert _application_identity() == (release, tree)
        receipt = _receipt_identity(run, release, worker, retained, positive=positive, environ=os.environ, variant=variant)
        if positive:
            # The release verifier compares this worker observation to its own variant pin.
            receipt["owned_fixture_tree"] = confirmed["source_tree"]
        return {**receipt, "application_tree": tree, "owned_fixture_variant": variant, "same_run_after_retry_and_restore": True,
                "reservations": 1, "assessments": 1, "in_flight_resume_verified": True, "ordinary_jobs": 1,
                "authenticated_worker_jobs": int(positive), "retained_editions_verified": len(retained),
                "missing_evidence_denied": True,
                "missing_evidence_control": denials["missing-row-denied" if positive else "native-denied"],
                "mismatched_evidence_control": {"wrong_revision": denials["mismatch-denied"],
                                                "wrong_run": denials["wrong-run-denied"]} if positive else None,
                "expired_lease_control": expired,
                "wrong_account_denied": True,
                "revoked_access_tested": True, "synthetic_provider": True, "production_dispatch": False}


def main(args, receipt_output, *, workflow_receipt=False):
    if (len(args) == 5 and args[0] == "--backend" and args[4] in FIXTURES
            and args[3] in ("missing", IMAGE_CONFIG)):
        _backend(Path(args[1]), int(args[2]), args[3], args[4])
        return
    if not (len(args) in (1, 2) and args[0] in ("missing", "published")
            and (len(args) == 1 or args[1] in FIXTURES)):
        raise SystemExit("Supply published or missing, optionally followed by cpp-only, c-only or mixed.")
    failure_exit = 1

    def enter_stage(code):
        nonlocal failure_exit
        if workflow_receipt and args[0] == "missing":
            failure_exit = code

    try:
        receipt = qualify(IMAGE_CONFIG if args[0] == "published" else "missing",
                          args[1] if len(args) == 2 else "cpp-only", enter_stage=enter_stage)
    except OwnedWorkerFailure as error:
        if workflow_receipt and args[0] == "missing":
            raise SystemExit(77) from None
        print(f"Owned native worker failed: {error}", file=receipt_output)
        raise SystemExit(1) from None
    except Exception as error:
        if failure_exit != 1:
            # Actions retains only this fixed exit code. Leave the private receipt empty.
            raise SystemExit(failure_exit) from None
        print(f"Owned native proof failed: {_worker_failure_marker(error)}", file=receipt_output)
        raise SystemExit(1) from None
    print(json.dumps(receipt, sort_keys=True), file=receipt_output)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--workflow-receipt"]:
        # The workflow discards process stdout and stderr, including import warnings.
        with os.fdopen(3, "w") as receipt_output:
            main(sys.argv[2:], receipt_output, workflow_receipt=True)
    else:
        main(sys.argv[1:], sys.stdout)
