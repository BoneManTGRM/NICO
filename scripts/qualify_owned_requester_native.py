"""Exercise the ordinary requester with one frozen NICO CMake fixture on disposable services."""
from contextlib import ExitStack, closing
from hashlib import sha256
from io import BytesIO
import json
import os
import re
from pathlib import Path
import sqlite3
import ssl
import subprocess
import sys
import traceback
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit

import httpx
from pypdf import PdfReader

from nico.self_serve_candidate.run_identity import is_requester_run_id
from scripts import requester_mounted_webkit_proof as mounted
from scripts.owned_requester_cpp_source import FIXTURES, IMAGE_CONFIG, IMAGE_MANIFEST, owned_source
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
    return {"schema": "nico.owned-requester-native-proof.v2", "assessment_run_id": run, "application_sha": release,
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
            # before changing exactly one binding in the issuer's input copy.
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
            changed = {**row, "worker_provenance": {**proof, "identity": {**binding, "revision": other}}}
            record = {**record, "stage_results": {**stages, "dependency_security_static_analysis": {
                **static, "scanner_execution_records": [changed]}}}

        try:
            authorize(record, payload)
        except HTTPException as exc:
            if (exc.status_code == 409 and isinstance(exc.detail, dict)
                    and exc.detail.get("code") == "automated_delivery_cpp_native_evidence_incomplete"):
                marker = "native-denied" if missing else "mismatch-denied"
                # One private marker per observed run, only after the real denial.
                (root / f"{marker}-{run}").touch()
            raise
        (root / f"denial-control-failed-{run}").touch()
        raise AssertionError("owned native evidence denial control unexpectedly passed")

    return observe


def _denied_pair(client, db, run):
    status = client.post(ROUTE + "progress", json={"run_id": run})
    assert status.status_code == 200 and status.json()["status"] == "completed"
    assert status.json()["available_locales"] == []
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
    contract, acquire, paths = owned_source(root, image if image != "missing" else "sha256:" + "0" * 64, variant=variant)
    release = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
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
        row = None
        if image != "missing":
            proof = {}
            def fixture_claim(run_id, repository, commit_sha, customer_id, project_id):
                return (run_id == scope["run_id"] and repository == scope["repository"] and commit_sha == fixture.commit
                        and customer_id == scope["customer_id"] and project_id == scope["project_id"]
                        and not (root / "revoke-synthetic-owner").exists())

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
            temporary.write_text(json.dumps(summary))
            temporary.replace(root / "worker-confirmed")
        return {"tree": fixture.tree, "paths": paths, "scanner": row}

    mounted._backend(root, port, owned_native_scan=native)


def _session(client, actor):
    response = client.post(ROUTE + "sign-in", json=mounted.FORM)
    assert response.status_code == 200
    state = parse_qs(urlsplit(response.json()["authorization_url"]).query)["state"][0]
    assert client.get(mounted._CALLBACK, params={"code": actor, "state": state}).status_code == 303
    prefill = client.get(mounted._PREFILL).json()
    assert {key: prefill[key] for key in mounted.FORM} == mounted.FORM
    return prefill


def _restore(client, run, locale):
    response = client.post(ROUTE + "recover", json={"action": "resume", "run_id": run, "locale": locale})
    assert response.status_code == 200
    state = parse_qs(urlsplit(response.json()["authorization_url"]).query)["state"][0]
    callback = client.get(mounted._CALLBACK, params={"code": "owner", "state": state})
    assert callback.status_code == 303
    restored = client.get(mounted._PREFILL)
    assert restored.status_code == 200
    assert (restored.json()["run_id"], restored.json()["locale"]) == (run, locale)


def _verify_repeated_download(client, run, locale, retained):
    for _ in range(2):
        response = client.post(ROUTE + "download", json={"run_id": run, "locale": locale})
        cache = {value.strip().lower() for value in response.headers.get("Cache-Control", "").split(",")}
        if (response.status_code != 200 or response.content != retained
                or response.headers.get("Content-Type") != "application/pdf"
                or response.headers.get("Content-Language") != locale or not {"private", "no-store"} <= cache):
            raise AssertionError("private retained edition readback failed")


def _application_identity():
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], check=True)
    commit, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"], text=True).splitlines()
    return commit, tree


def qualify(image, variant="cpp-only"):
    release, tree = _application_identity()
    fixture = FIXTURES[variant]
    positive = image != "missing"
    if positive and os.environ.get("NICO_TEST_DATABASE_URL") != DATABASE:
        raise RuntimeError("requires the isolated CI fixture Postgres service")
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="nico-owned-requester-native-")))
        port = mounted._port()
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
                        "-subj", "/CN=nico.front.test", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(root / "key"), "-out", str(root / "cert")],
                       capture_output=True, check=True, timeout=15)
        mounted._write_policy(root, mounted.OWNER)
        (root / "simulated-github-head").write_text(fixture.commit)
        origin = f"https://127.0.0.1:{port}"
        env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL") if key in os.environ}
        env.update(NICO_REQUESTER_ORIGIN=mounted._ORIGIN, NICO_REQUESTER_GITHUB_CALLBACK=mounted._ORIGIN + mounted._CALLBACK,
                   NICO_REQUESTER_ENTRY_ENABLED="1", NICO_REQUESTER_PREFILL_ENABLED="1", NICO_REQUESTER_HANDOFF_ENABLED="1",
                   NICO_REQUESTER_PREFILL_RETENTION_VERIFIED="1", NICO_REQUESTER_TERMS_REVISION="ordinary-v1",
                   NICO_REQUESTER_GITHUB_CLIENT_ID="fixture_id", NICO_REQUESTER_GITHUB_CLIENT_SECRET="fixture",
                   NICO_REQUESTER_BACKEND_ORIGIN=origin, NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED="1",
                   NICO_REQUESTER_ISSUER_POLICY_FILE=str(root / "issuer-policy.json"))
        if positive:
            env["NICO_TEST_DATABASE_URL"] = DATABASE
        proc = subprocess.Popen([sys.executable, "-m", __spec__.name, "--backend", str(root), str(port), image, variant],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stack.callback(mounted._stop, proc)
        mounted._ready(proc, port)

        def client():
            return stack.enter_context(httpx.Client(base_url=origin, verify=ssl.create_default_context(cafile=str(root / "cert")),
                trust_env=False, follow_redirects=False, timeout=15, headers={"Origin": mounted._ORIGIN, "Sec-Fetch-Site": "same-origin"}))

        owner = client()
        form = _session(owner, "owner")
        request = {key: form[key] for key in ("handoff_id", "locale", "terms_shown")}
        first = owner.post(mounted._ACCEPT, json=request)
        assert first.status_code == 200
        run = first.json()["run_id"]
        assert is_requester_run_id(run)
        retry = owner.post(mounted._ACCEPT, json=request)
        assert retry.status_code == 200 and retry.json() == first.json() and owner.get(mounted._PREFILL).json()["run_id"] == run

        observed = root / (("mismatch-denied-" if positive else "native-denied-") + run)
        deadline = monotonic() + (300 if positive else 60)
        while not observed.exists():
            if (root / f"denial-control-failed-{run}").exists():
                raise AssertionError("owned native evidence denial control unexpectedly passed")
            if (root / "native-failure").exists():
                raise OwnedWorkerFailure(run, (root / "native-failure").read_text())
            mounted._require_fixture_worker(root, run)
            if monotonic() >= deadline:
                raise AssertionError("owned qualification observation timed out")
            sleep(.2)
        db = stack.enter_context(closing(sqlite3.connect(f"file:{root / 'synthetic.sqlite'}?mode=ro", uri=True)))
        denied = _denied_pair(owner, db, run)
        if positive:
            (root / "restore-verified-evidence").touch()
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
        colleague = client()
        _session(colleague, "colleague")
        assert colleague.post(ROUTE + "progress", json={"run_id": run}).status_code == 404
        for locale in ("en", "es-MX"):
            body = {"run_id": run, "locale": locale}
            assert colleague.post(ROUTE + "download", json=body).status_code == 404
            if positive:
                _verify_repeated_download(owner, run, locale, retained[locale])
                pages = PdfReader(BytesIO(retained[locale])).pages
                text = " ".join(" ".join(page.extract_text().split()) for page in list(pages)[1:])
                tally = "1/1 tests passed" if locale == "en" else "1/1 pruebas aprobadas"
                for label in ("ASan", "UBSan"):
                    assert f"{label} CTest: {tally}" in text
                for kind, spanish_label in (("address", "direcciones"), ("undefined", "comportamiento indefinido")):
                    replay = (f"Isolated binary replays / {kind}: 1/1 bound; 1/1 passed." if locale == "en" else
                              f"Repeticiones aisladas de binarios / {spanish_label}: 1/1 vinculadas; 1/1 aprobadas.")
                    assert replay in text
                baseline = ("Baseline native tests: executed=1/1; passed=1/1." if locale == "en" else
                            "Pruebas nativas base: ejecutadas=1/1; aprobadas=1/1.")
                compiled = ("C/C++ project execution: build completed." if locale == "en" else
                            "Ejecución del proyecto C/C++: compilación completada.")
                assert baseline in text and compiled in text
            else:
                assert owner.post(ROUTE + "download", json=body).status_code == 404
        if positive:
            (root / "revoke-synthetic-owner").touch()
            assert owner.post(ROUTE + "progress", json={"run_id": run}).status_code == 404
            for locale in retained:
                assert owner.post(ROUTE + "download", json={"run_id": run, "locale": locale}).status_code == 404
        assert _application_identity() == (release, tree)
        receipt = _receipt_identity(run, release, json.loads((root / "worker-confirmed").read_text()) if positive else None, retained,
                                    positive=positive, environ=os.environ, variant=variant)
        return {**receipt, "application_tree": tree, "owned_fixture_variant": variant, "same_run_after_retry_and_restore": True,
                "ordinary_jobs": 1, "authenticated_worker_jobs": int(positive), "retained_editions_verified": len(retained),
                "missing_evidence_denied": not positive, "missing_evidence_control": denied if not positive else None,
                "mismatched_evidence_control": {"source_commit_mismatch_denied": True, **denied} if positive else None,
                "wrong_account_denied": True,
                "revoked_access_tested": positive, "synthetic_provider": True, "production_dispatch": False}


def main(args, receipt_output):
    if (len(args) == 5 and args[0] == "--backend" and args[4] in FIXTURES
            and args[3] in ("missing", IMAGE_CONFIG)):
        _backend(Path(args[1]), int(args[2]), args[3], args[4])
        return
    if not (len(args) in (1, 2) and args[0] in ("missing", "published")
            and (len(args) == 1 or args[1] in FIXTURES)):
        raise SystemExit("Supply published or missing, optionally followed by cpp-only, c-only or mixed.")
    try:
        receipt = qualify(IMAGE_CONFIG if args[0] == "published" else "missing",
                          args[1] if len(args) == 2 else "cpp-only")
    except OwnedWorkerFailure as error:
        print(f"Owned native worker failed: {error}", file=receipt_output)
        raise SystemExit(1) from None
    except Exception as error:
        print(f"Owned native proof failed: {_worker_failure_marker(error)}", file=receipt_output)
        raise SystemExit(1) from None
    print(json.dumps(receipt, sort_keys=True), file=receipt_output)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--workflow-receipt"]:
        # The workflow discards process stdout and stderr, including import warnings.
        with os.fdopen(3, "w") as receipt_output:
            main(sys.argv[2:], receipt_output)
    else:
        main(sys.argv[1:], sys.stdout)
