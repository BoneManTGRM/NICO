"""Prove NICO owns requester issuance independently of browser traffic."""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest
from reportlab.pdfgen import canvas

from nico.self_serve_candidate import issuer_worker as worker
from nico.self_serve_candidate.issuer_policy import IssuerPolicy, current_native_policy
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from tests.test_self_serve_report_issuance import issuer_fixture


def policy_for(commit):
    return {"policy": "ordinary-zero-review-en-es-MX-v1", "app_id": 56, "installation_id": 34,
            "repository_id": 78, "recipient_actor_id": 12, "commit_sha": commit}


async def _issuer_tick(app, **kwargs):
    async with worker.native_issuer_client(app) as client:
        return await worker.reconcile_requester_reports(client, **kwargs)


def test_worker_requires_separate_commissioning(tmp_path, monkeypatch):
    app, store, record, url, sara, generic, recipient = issuer_fixture(tmp_path, monkeypatch)
    policy = policy_for(record["identity"]["commit_sha"])
    with TestClient(app) as client:
        assert client.post("/internal/requester-reports/candidates", headers={"x-nico-admin-token": sara},
                           json={"policy_scope": policy}).status_code == 404
        with pytest.raises(RuntimeError, match="issuer_backend_unavailable"):
            asyncio.run(_issuer_tick(app, policy=policy))
    with pytest.raises(ValueError):
        IssuerPolicy.model_validate({**policy, "commit_sha": "HEAD"})
    assert not store.available_locales(store.bound_run(record["identity"]["run_id"], recipient))


def test_worker_refuses_new_ordinary_grant_without_seven_controls(tmp_path, monkeypatch):
    import subprocess
    from nico.comprehensive_run_record import FINAL_REPORT_STAGE_ID, REQUESTER_SOURCE_POLICY

    # A legacy record without a snapshot is denied before scoring. Exercise
    # the actual score boundary with a disposable, local-only source instead.
    source = tmp_path / "source"
    source.mkdir()
    git = ["git", "-C", str(source), "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git, "init", "-q"], check=True)
    (source / "README.md").write_text("NICO offline denial fixture\n", encoding="utf-8")
    subprocess.run([*git, "add", "README.md"], check=True)
    subprocess.run([*git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-qm", "Owned input for the unscored report check"], check=True)
    app, store, record, _, _, _, recipient = issuer_fixture(
        tmp_path, monkeypatch, automatic=True, local_source=source,
    )
    assert record["stage_results"][FINAL_REPORT_STAGE_ID]["requester_source_policy"] == REQUESTER_SOURCE_POLICY
    bound = store.bound_run(record["identity"]["run_id"], recipient)
    policy = policy_for(bound.commit)
    policy_file = tmp_path / "native-policy.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")

    # Prove this refusal came from the protected score check, not a generic 409.
    with pytest.raises(ValueError, match="^ordinary_final_seven_controls_required$"):
        store.prepared_pair(record=record, recipient=recipient, policy=IssuerPolicy.model_validate(policy))
    assert asyncio.run(_issuer_tick(app, policy=policy)) == {"activated": 0, "blocked": 1, "next_after": None}
    assert not store.available_locales(bound)
    with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_report_grants").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (0,)


def test_worker_recovers_prepared_and_ambiguous_activation_failures(tmp_path, monkeypatch):
    # Exercise real transactions on explicitly labelled private receipts,
    # without granting a synthetic assessment authority for Ordinary delivery.
    app, store, record, url, sara, generic, recipient = issuer_fixture(
        tmp_path, monkeypatch, automatic=True, pilot=True,
    )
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

    policy_file = tmp_path / "native-policy.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")

    # No external password, generic administrator, or requester can gain access.
    # Even forging the name of the ASGI scope key cannot cross this boundary.
    with TestClient(app) as browser:
        for token in (sara, generic, "requester-cookie"):
            headers = {"x-nico-admin-token": token, "nico.requester_issuer": "true"}
            for operation in ("candidates", "inspect", "prepare", "read-en", "activate", "revoke"):
                if operation == "candidates":
                    reply = browser.post("/internal/requester-reports/candidates", headers=headers,
                                         json={"policy_scope": policy})
                elif operation == "inspect":
                    reply = browser.get(url + operation, headers=headers)
                else:
                    reply = browser.post(url + operation, headers=headers, json={"revision": bound.revision})
                assert reply.status_code == 403
    for option in ("NICO_SARA_OPERATOR_PASSWORD", "NICO_COMPREHENSIVE_OPERATOR_PASSWORD", "NICO_ADMIN_TOKEN"):
        monkeypatch.delenv(option, raising=False)

    async def scenario():
        nonlocal mode
        async with worker.native_issuer_client(app) as backend:
            async def transport(request):
                attempts.append(request.url.path)
                assert not {"x-nico-admin-token", "authorization", "cookie"}.intersection(request.headers)
                if mode == "withdraw" and request.url.path.endswith("/activate"):
                    policy_file.unlink()
                upstream = await backend.request(request.method, request.url.path, headers=dict(request.headers),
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

            async with httpx.AsyncClient(base_url="https://backend.example.test",
                                         transport=httpx.MockTransport(transport)) as client:
                async def tick(**changes):
                    return await worker.reconcile_requester_reports(client, policy={**policy, **changes}, pilot=True)

                for changes in ({"recipient_actor_id": 99}, {"repository_id": 80}, {"app_id": 8},
                                {"installation_id": 35}, {"commit_sha": "f" * 40}):
                    policy_file.write_text(json.dumps(policy | changes))
                    assert await tick(**changes) == {"activated": 0, "blocked": 0, "next_after": None}
                policy_file.write_text(json.dumps(policy))
                for mode in ("tamper", "draft"):
                    assert await tick() == {"activated": 0, "blocked": 1, "next_after": None}
                    assert not store.available_locales(bound)
                    assert url + "activate" not in attempts
                delegated = IssuerPolicy.model_validate(policy)
                prepared = store.prepared_pair(record=record, recipient=recipient, policy=delegated)
                assert {edition.locale for edition in prepared} == {"en", "es-MX"}
                mode = "withdraw"
                try:
                    result = await tick()
                except RuntimeError as exc:
                    assert str(exc) == "issuer_backend_unavailable"
                else:
                    assert result["activated"] == 0
                assert not store.available_locales(bound)
                from nico.self_serve_candidate.download_binding import DownloadUnavailable
                with pytest.raises(DownloadUnavailable):
                    store.prepared_pair(record=record, recipient=recipient)
                assert not policy_file.exists()
                assert store.prepared_pair(record=record, recipient=recipient, policy=delegated) == prepared
                mode = "lost"
                policy_file.write_text(json.dumps(policy))
                # Both workers see the same durable prepared pair. A commit can
                # succeed before its acknowledgment reaches either worker.
                replies = await asyncio.gather(tick(), tick())
                assert any(reply.get("unconfirmed") == 1 for reply in replies)
                assert store.available_locales(bound) == ["en", "es-MX"]
                with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
                    assert db.execute("SELECT state FROM nico_self_serve_report_grants").fetchall() == [("active",)]
                    assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (2,)
                mode = "retry"
                assert (await tick())["activated"] == 0
                assert 2 <= attempts.count(url + "activate") <= 3  # includes the declined activation
                assert store.revoke_pair(run_id=run_id, revision=bound.revision)
                assert (await tick())["activated"] == 0
                assert not store.available_locales(bound)
    asyncio.run(scenario())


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
                           commit_sha=expected["commit_sha"], authorizer="NICO", authorizer_role="Issuer",
                           authorized_at="fixture", authorization_reason="fixture",
                           source_pdf_sha256="5" * 64, authorization_mode="automated", report_language=locale)
    worker._verify_certificate(raw, **expected)
    for changed in ({"repository": "Example/Re"}, {"run_id": expected["run_id"][:-1]},
                    {"commit_sha": expected["commit_sha"][:-1]}, {"locale": "en" if locale == "es-MX" else "es-MX"}):
        with pytest.raises(ValueError):
            worker._verify_certificate(raw, **(expected | changed))



def test_native_policy_requires_flag_and_a_private_regular_delegation(tmp_path, monkeypatch):
    policy = policy_for("a" * 40)
    path = tmp_path / "policy.json"
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(path))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    assert current_native_policy() is None
    for content in (b"{}", b"0" * 4097, json.dumps(policy | {"commit_sha": "HEAD"}).encode()):
        path.write_bytes(content)
        assert current_native_policy() is None
    path.write_text(json.dumps(policy))
    assert current_native_policy() == IssuerPolicy.model_validate(policy)
    monkeypatch.delenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED")
    assert current_native_policy() is None
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(tmp_path))
    assert current_native_policy() is None
