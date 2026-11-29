"""Exercise the SARA caller across a real issuer boundary, including lost acknowledgments."""
from hashlib import sha256
from io import BytesIO
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest
from reportlab.pdfgen import canvas

from nico.self_serve_candidate import issuer_worker as worker
from nico.self_serve_candidate.issuer_policy import IssuerPolicy
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from tests.test_self_serve_report_issuance import issuer_fixture


def policy_for(commit):
    return {"policy": "ordinary-zero-review-en-es-MX-v1", "app_id": 56, "installation_id": 34,
            "repository_id": 78, "recipient_actor_id": 12, "commit_sha": commit}


def test_worker_requires_separate_commissioning(tmp_path, monkeypatch):
    app, store, record, url, sara, generic, recipient = issuer_fixture(tmp_path, monkeypatch)
    policy = policy_for(record["identity"]["commit_sha"])
    with TestClient(app) as client:
        assert client.post("/internal/requester-reports/candidates", headers={"x-nico-admin-token": sara},
                           json={"policy_scope": policy}).status_code == 404
        with pytest.raises(RuntimeError, match="issuer_backend_unavailable"):
            worker.reconcile_requester_reports(client, credential=sara, policy=policy)
    with pytest.raises(ValueError):
        IssuerPolicy.model_validate({**policy, "commit_sha": "HEAD"})
    assert not store.available_locales(store.bound_run(record["identity"]["run_id"], recipient))


def test_worker_recovers_prepared_and_ambiguous_activation_failures(tmp_path, monkeypatch):
    app, store, record, url, sara, generic, recipient = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    run_id = record["identity"]["run_id"]
    bound = store.bound_run(run_id, recipient)
    policy = policy_for(bound.commit)
    mode = "tamper"
    attempts = []
    fake = BytesIO()
    page = canvas.Canvas(fake, invariant=True)
    page.drawString(72, 700, "Synthetic draft")
    page.save()
    draft = fake.getvalue()

    with TestClient(app) as backend:
        def transport(request):
            attempts.append(request.url.path)
            upstream = backend.request(request.method, request.url.path, headers=dict(request.headers),
                                       content=request.content)
            if mode == "tamper" and request.url.path.endswith("/read-en"):
                return httpx.Response(200, headers=upstream.headers, content=upstream.content[:-1] + b"X")
            if mode == "draft" and request.url.path.endswith("/prepare"):
                prepared = upstream.json()
                prepared["editions"]["en"] = {"size": len(draft), "sha256": sha256(draft).hexdigest()}
                return httpx.Response(200, json=prepared)
            if mode == "draft" and request.url.path.endswith("/read-en"):
                return httpx.Response(200, content=draft, headers={"Content-Type": "application/pdf",
                                                                    "Content-Language": "en"})
            if mode == "lost" and request.url.path.endswith("/activate"):
                assert upstream.status_code == 200
                raise httpx.ReadError("synthetic acknowledgment lost")
            return httpx.Response(upstream.status_code, content=upstream.content, headers=upstream.headers)

        with httpx.Client(base_url="https://backend.example.test", transport=httpx.MockTransport(transport)) as client:
            def tick(*, credential=sara, **changes):
                return worker.reconcile_requester_reports(client, credential=credential, policy={**policy, **changes})

            for wrong in (generic, "requester-cookie"):
                with pytest.raises(RuntimeError, match="issuer_backend_unavailable"):
                    tick(credential=wrong)
            for changes in ({"recipient_actor_id": 99}, {"repository_id": 80}, {"app_id": 8},
                            {"installation_id": 35}, {"commit_sha": "f" * 40}):
                assert tick(**changes) == {"activated": 0, "blocked": 0, "next_after": None}
            for mode in ("tamper", "draft"):
                assert tick() == {"activated": 0, "blocked": 1, "next_after": None}
                assert not store.available_locales(bound)
                assert url + "activate" not in attempts
            mode = "lost"
            with pytest.raises(httpx.ReadError):
                tick()
            assert store.available_locales(bound) == ["en", "es-MX"]
            mode = "retry"
            assert tick()["activated"] == 0
            assert attempts.count(url + "activate") == 1
            assert store.revoke_pair(run_id=run_id, revision=bound.revision)
            assert tick()["activated"] == 0
            assert not store.available_locales(bound)


def test_issuer_cursor_excludes_legacy_and_invalid_namespace_before_limit(tmp_path):
    path = tmp_path / "cursor.sqlite"
    policy = IssuerPolicy.model_validate(policy_for("f" * 40))
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE nico_comprehensive_runs(run_id, repository, commit_sha, customer_id, "
                   "project_id, revision, integrity_sha256, status, terminal)")
        db.execute("CREATE TABLE nico_comprehensive_intake_reservations(run_id, status, accepted_commit_sha, payload)")
        db.execute(GRANT_SCHEMA)
        ids = ["comprun_5251" + f"{i:028x}" for i in range(17)]
        excluded = ["comprun_0000" + f"{i:028x}" for i in range(20)] + ["comprun_525100z", "comprun_5251" + "g"*28]
        for run_id in ids + excluded:
            binding = {"actor_id": 12, "app_id": 56, "installation_id": 34, "repository_id": 78,
                       "request_sha256": "sha256:" + "f"*64, "source_commit": policy.commit_sha}
            payload = {"requester_binding": binding, "provider": "github", "repository": "Example/Repo",
                       "run_id": run_id, "customer_id": "github-user-12", "project_id": "github-repository-78"}
            db.execute("INSERT INTO nico_comprehensive_runs VALUES (?, ?, ?, ?, ?, 1, 'ok', 'review_required', 1)",
                       (run_id, payload["repository"], policy.commit_sha, payload["customer_id"], payload["project_id"]))
            db.execute("INSERT INTO nico_comprehensive_intake_reservations VALUES (?, 'accepted', ?, ?)",
                       (run_id, policy.commit_sha, json.dumps(payload)))
    store = RequesterReportStore(lambda: sqlite3.connect(path), dialect="sqlite")
    page = store.candidate_page(policy, None)
    assert [r["run_id"] for r in page["runs"]] == ids[:16]
    assert page["next_after"] == ids[15]
    page = store.candidate_page(policy, ids[15])
    assert [r["run_id"] for r in page["runs"]] == ids[16:]
    assert page["next_after"] is None


@pytest.mark.parametrize("locale", ["en", "es-MX"])
def test_independent_certificate_check_requires_exact_label_values(locale):
    from nico.comprehensive_authorized_report_v1 import _certificate_pdf

    expected = {"locale": locale, "run_id": "comprun_5251" + "a" * 28,
                "repository": "Example/Repo", "commit_sha": "d" * 40}
    raw = _certificate_pdf(run_id=expected["run_id"], repository=expected["repository"],
                           commit_sha=expected["commit_sha"], authorizer="SARA", authorizer_role="Issuer",
                           authorized_at="fixture", authorization_reason="fixture",
                           source_pdf_sha256="5" * 64, authorization_mode="automated", report_language=locale)
    worker._verify_certificate(raw, **expected)
    for changed in ({"repository": "Example/Re"}, {"run_id": expected["run_id"][:-1]},
                    {"commit_sha": expected["commit_sha"][:-1]}, {"locale": "en" if locale == "es-MX" else "es-MX"}):
        with pytest.raises(ValueError):
            worker._verify_certificate(raw, **(expected | changed))
