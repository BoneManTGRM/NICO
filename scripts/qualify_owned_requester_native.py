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
from scripts.owned_requester_cpp_source import FIXTURE_COMMIT, FIXTURE_TREE, IMAGE_CONFIG, owned_source
from scripts.qualify_cppcheck_worker_control import consume_control

DATABASE = "postgresql://nico:nico@127.0.0.1:5432/nico"
ROUTE = "/requester/self-serve/"


_EVIDENCE_DIGESTS = ("worker_receipt_sha256", "compiler_sha256", "baseline_sha256", "runtime_sha256")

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


def _receipt_identity(run, release, worker, pdfs, *, positive, environ):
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
        binding = {"assessment_run_id": run, "application_sha": release, "source_sha": FIXTURE_COMMIT}
        if (not isinstance(worker, dict) or set(worker) != set(binding).union(_EVIDENCE_DIGESTS)
                or any(worker[key] != value for key, value in binding.items())
                or any(not isinstance(worker[key], str) or re.fullmatch(r"[0-9a-f]{64}", worker[key]) is None
                       for key in _EVIDENCE_DIGESTS)):
            raise ValueError("owned_requester_worker_binding_invalid")
        evidence = {key: worker[key] for key in _EVIDENCE_DIGESTS}
    elif worker is not None:
        raise ValueError("owned_requester_unexpected_worker")
    return {"schema": "nico.owned-requester-native-proof.v1", "assessment_run_id": run, "application_sha": release,
            "owned_fixture_commit": FIXTURE_COMMIT, "owned_fixture_tree": FIXTURE_TREE, "actions": actions,
            "worker_evidence": evidence, "pdf_sha256": pdf_digests}


def _backend(root, port, image):
    from nico import comprehensive_api_routes as ordinary

    contract, acquire, paths = owned_source(root, image if image != "missing" else "sha256:" + "0" * 64)
    release = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    authorize = ordinary.require_automated_delivery_authorization

    def observe(record, payload):
        try:
            return authorize(record, payload)
        except Exception as exc:
            if (getattr(exc, "status_code", 0) == 409 and
                    getattr(exc, "detail", {}).get("code") == "automated_delivery_cpp_native_evidence_incomplete"):
                (root / "native-denied").touch()
            raise

    ordinary.require_automated_delivery_authorization = observe

    def native(identity, reservation):
        scope = {name: identity[name] for name in ("customer_id", "project_id", "run_id", "repository")}
        binding = reservation["payload"]["requester_binding"]
        assert (is_requester_run_id(scope["run_id"]) and reservation["status"] == "accepted"
                and reservation["run_id"] == scope["run_id"]
                and identity["commit_sha"] == reservation["accepted_commit_sha"] == binding["source_commit"] == FIXTURE_COMMIT
                and scope["repository"] == mounted.FORM["repository"] and binding["actor_id"] == mounted.OWNER
                and binding["repository_id"] == mounted.REPOSITORY
                and scope["customer_id"] == f"github-user-{mounted.OWNER}"
                and scope["project_id"] == f"github-repository-{mounted.REPOSITORY}")
        row = None
        if image != "missing":
            proof = {}
            try:
                receipt = consume_control(contract, None, FIXTURE_TREE, FIXTURE_COMMIT, release, proof,
                                          requester_scope=scope, acquire=acquire)
                row = proof["published_scanner_record"]
                assert all(row.get(field) == value for field, value in scope.items())
                assert row["commit_sha"] == FIXTURE_COMMIT and row["raw_artifact_sha256"] == receipt["receipt_sha256"]
                assert row["completed"] is True and row["findings"] == []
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
            summary = {"assessment_run_id": binding["run_id"], "application_sha": binding["release_revision"],
                       "source_sha": binding["revision"], "worker_receipt_sha256": receipt["receipt_sha256"]}
            for kind in ("compiler", "baseline", "runtime"):
                summary[kind + "_sha256"] = provenance["native_artifacts"]["project-" + kind + "-evidence"]["sha256"]
            temporary = root / "worker-confirmed.tmp"
            temporary.write_text(json.dumps(summary))
            temporary.replace(root / "worker-confirmed")
        return {"tree": FIXTURE_TREE, "paths": paths, "scanner": row}

    mounted._backend(root, port, owned_native_scan=native)


def _session(client, actor):
    response = client.post(ROUTE + "sign-in", json=mounted.FORM)
    assert response.status_code == 200
    state = parse_qs(urlsplit(response.json()["authorization_url"]).query)["state"][0]
    assert client.get(mounted._CALLBACK, params={"code": actor, "state": state}).status_code == 303
    prefill = client.get(mounted._PREFILL).json()
    assert {key: prefill[key] for key in mounted.FORM} == mounted.FORM
    return prefill


def qualify(image):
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
        (root / "simulated-github-head").write_text(FIXTURE_COMMIT)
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
        proc = subprocess.Popen([sys.executable, "-m", __spec__.name, "--backend", str(root), str(port), image],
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

        observed = root / ("worker-confirmed" if positive else "native-denied")
        deadline = monotonic() + (300 if positive else 60)
        while not observed.exists():
            if (root / "native-failure").exists():
                raise OwnedWorkerFailure(run, (root / "native-failure").read_text())
            mounted._require_fixture_worker(root, run)
            if monotonic() >= deadline:
                raise AssertionError("owned qualification observation timed out")
            sleep(.2)
        retained = mounted._wait_for_approved(root, run, FIXTURE_COMMIT) if positive else {}
        progress = owner.post(ROUTE + "progress", json={"run_id": run})
        assert progress.status_code == 200 and progress.json()["status"] == "completed"
        assert set(progress.json()["available_locales"]) == set(retained)
        db = stack.enter_context(closing(sqlite3.connect(root / "synthetic.sqlite")))
        assert db.execute("SELECT COUNT(*) FROM fixture_jobs").fetchone() == (1,)
        colleague = client()
        _session(colleague, "colleague")
        for locale in ("en", "es-MX"):
            body = {"run_id": run, "locale": locale}
            assert colleague.post(ROUTE + "download", json=body).status_code == 404
            response = owner.post(ROUTE + "download", json=body)
            if positive:
                assert response.status_code == 200 and response.content == retained[locale]
                pages = PdfReader(BytesIO(response.content)).pages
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
                assert response.status_code == 404
        if positive:
            (root / "revoke-synthetic-owner").touch()
            for locale in retained:
                assert owner.post(ROUTE + "download", json={"run_id": run, "locale": locale}).status_code == 404
        else:
            for table in ("fixture_renders", "nico_self_serve_report_grants", "nico_self_serve_retained_editions"):
                assert db.execute("SELECT COUNT(*) FROM " + table).fetchone() == (0,)
        release = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        receipt = _receipt_identity(run, release, json.loads(observed.read_text()) if positive else None, retained,
                                    positive=positive, environ=os.environ)
        return {**receipt, "same_run_after_retry_and_restore": True,
                "ordinary_jobs": 1, "authenticated_worker_jobs": int(positive), "retained_editions_verified": len(retained),
                "missing_evidence_denied": not positive, "wrong_account_denied": True,
                "revoked_access_tested": positive, "synthetic_provider": True, "production_dispatch": False}


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--backend":
        _backend(Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
    elif len(sys.argv) == 2 and sys.argv[1] in ("missing", "published"):
        try:
            receipt = qualify(IMAGE_CONFIG if sys.argv[1] == "published" else "missing")
        except OwnedWorkerFailure as error:
            raise SystemExit(f"Owned native worker failed: {error}") from None
        except Exception as error:
            location = traceback.extract_tb(error.__traceback__)[-1]
            raise SystemExit(f"Owned native proof failed at {Path(location.filename).name}:{location.lineno} "
                             f"({type(error).__name__})") from None
        print(json.dumps(receipt, sort_keys=True))
    else:
        raise SystemExit("Supply published for the pinned full-project image or missing for the denial control.")
