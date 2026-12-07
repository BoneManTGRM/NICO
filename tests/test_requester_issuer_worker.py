"""Prove NICO owns requester issuance independently of browser traffic."""
import asyncio
from hashlib import sha256
from io import BytesIO
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
from pypdf import PdfReader
import pytest
from reportlab.pdfgen import canvas

from nico.self_serve_candidate import issuer_worker as worker
from nico.self_serve_candidate.download_binding import Edition, private_download
from nico.self_serve_candidate.issuer_policy import IssuerPolicy, current_native_policy
from nico.self_serve_candidate.pilot_receipt import DISCLOSURES, HEADINGS
from nico.self_serve_candidate.report_store import GRANT_SCHEMA, RequesterReportStore
from tests.test_self_serve_report_issuance import issuer_fixture


def policy_for(commit):
    return {"policy": "ordinary-zero-review-en-es-MX-v1", "app_id": 56, "installation_id": 34,
            "repository_id": 78, "recipient_actor_id": 12, "commit_sha": commit}


async def _worker_tick(app, **kwargs):
    async with worker.native_issuer_client(app) as client:
        return await worker.reconcile_requester_reports(client, **kwargs)


def test_worker_requires_separate_commissioning(tmp_path, monkeypatch):
    app, store, record, url, sara, generic, recipient = issuer_fixture(tmp_path, monkeypatch)
    policy = policy_for(record["identity"]["commit_sha"])
    with TestClient(app) as client:
        assert client.post("/internal/requester-reports/candidates", headers={"x-nico-admin-token": sara},
                           json={"policy_scope": policy}).status_code == 404
        with pytest.raises(RuntimeError, match="issuer_backend_unavailable"):
            asyncio.run(_worker_tick(app, policy=policy))
    with pytest.raises(ValueError):
        IssuerPolicy.model_validate({**policy, "commit_sha": "HEAD"})
    assert not store.available_locales(store.bound_run(record["identity"]["run_id"], recipient))


def test_worker_withholds_both_ordinary_editions_without_original_scanner_evidence(tmp_path, monkeypatch):
    app, store, record, _, _, _, recipient = issuer_fixture(tmp_path, monkeypatch, automatic=True)
    bound = store.bound_run(record["identity"]["run_id"], recipient)
    policy = policy_for(bound.commit)
    policy_file = tmp_path / "ordinary-policy.json"
    policy_file.write_text(json.dumps(policy))
    monkeypatch.setenv("NICO_REQUESTER_ISSUER_POLICY_FILE", str(policy_file))
    monkeypatch.setenv("NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED", "1")
    assert app.state.synthetic_issuer_handoff.can_issue_reports(bound.run_id, bound.actor_id)
    outcome = asyncio.run(_worker_tick(app, policy=policy))
    assert outcome == {"activated": 0, "blocked": 1, "next_after": None}
    assert not store.available_locales(bound)
    with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
        assert db.execute("SELECT count(*) FROM nico_self_serve_report_grants").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM nico_self_serve_retained_editions").fetchone() == (0,)


def test_worker_recovers_prepared_and_ambiguous_activation_failures(tmp_path, monkeypatch):
    app, store, record, url, sara, generic, recipient = issuer_fixture(tmp_path, monkeypatch, automatic=True, pilot=True)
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
                    with pytest.raises(RuntimeError, match="issuer_backend_unavailable"):
                        await tick(**changes)
                policy_file.write_text(json.dumps(policy))
                provider = app.state.synthetic_issuer_provider
                provider.revoked.add(bound.actor_id)
                assert await tick() == {"activated": 0, "blocked": 1, "next_after": None}
                assert not store.prepared_pair(record=record, recipient=recipient, policy=IssuerPolicy.model_validate(policy))
                provider.revoked.clear()
                for mode in ("tamper", "draft"):
                    assert await tick() == {"activated": 0, "blocked": 1, "next_after": None}
                    assert not store.available_locales(bound)
                    assert url + "activate" not in attempts
                mode = "withdraw"
                try:
                    result = await tick()
                except RuntimeError as exc:
                    assert str(exc) == "issuer_backend_unavailable"
                else:
                    assert result["activated"] == 0
                assert not store.available_locales(bound)
                assert not policy_file.exists()
                assert (await backend.get(url + "inspect")).status_code == 409
                pending = store.prepared_pair(record=record, recipient=recipient,
                                              policy=IssuerPolicy.model_validate(policy))
                assert {edition.locale for edition in pending} == {"en", "es-MX"}
                mode = "lost"
                policy_file.write_text(json.dumps(policy))
                # Both workers see the same durable prepared pair. A commit can
                # succeed before its acknowledgment reaches either worker.
                replies = await asyncio.gather(tick(), tick())
                assert any(reply.get("unconfirmed") == 1 for reply in replies)
                assert store.available_locales(bound) == ["en", "es-MX"]
                for edition in pending:
                    reply = private_download(recipient, Edition(run_id, edition.locale), store=store.for_authorized_run(bound))
                    saved = tmp_path / f"disclosed-{edition.locale}.pdf"
                    saved.write_bytes(reply.content)
                    assert sha256(saved.read_bytes()).hexdigest() == edition.binding.sha256_hex
                    with saved.open("rb") as source:
                        page, = PdfReader(source, strict=True).pages
                        text = " ".join(page.extract_text().split())
                    assert HEADINGS[edition.locale] in text and DISCLOSURES[edition.locale] in text
                with sqlite3.connect(tmp_path / "issuance.sqlite") as db:
                    assert db.execute("SELECT state FROM nico_self_serve_report_grants").fetchall() == [("active",)]
                    assert db.execute("SELECT COUNT(*) FROM nico_self_serve_retained_editions").fetchone() == (2,)
                mode = "retry"
                assert (await tick())["activated"] == 0
                assert 2 <= attempts.count(url + "activate") <= 3  # includes the declined activation
                revoked = await backend.post(url + "revoke", json={"revision": bound.revision})
                assert revoked.status_code == 200 and revoked.json() == {"state": "revoked"}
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
    from nico.comprehensive_automated_delivery_v1 import _prepare_automated_delivery_pdf
    from nico.comprehensive_review_decision_v1 import review_artifact_identity
    from nico.self_serve_candidate.report_evidence import original_report_evidence
    from tests.test_automated_pdf_download_seam import _fixture

    record, _ = _fixture(locale)
    original = original_report_evidence(record)
    prepared = _prepare_automated_delivery_pdf(record, expected_artifact_identity=review_artifact_identity(record),
                                               native_requester=True, original_evidence=original)
    evidence = {**original, "edition_body_sha256": {"en": "5" * 64, "es-MX": "6" * 64}}
    evidence["edition_body_sha256"][locale] = prepared.authorization["source_pdf_sha256"]
    expected = {"locale": locale, **{key: record["identity"][key] for key in ("run_id", "repository", "commit_sha")}}
    assert worker._verify_certificate(prepared.pdf_bytes, **expected, evidence=evidence) == original["assessment_evidence_sha256"]
    for changed in ({"repository": "Other/Repo"}, {"run_id": expected["run_id"][:-1]},
                    {"commit_sha": expected["commit_sha"][:-1]}, {"locale": "en" if locale == "es-MX" else "es-MX"}):
        with pytest.raises(ValueError):
            worker._verify_certificate(prepared.pdf_bytes, **(expected | changed), evidence=evidence)
    for changed in ({"original_pdf_sha256": "0" * 64}, {"assessment_evidence_sha256": "0" * 64},
                    {"report_id": "different"}, {"evidence_ledger_id": "different"},
                    {"edition_body_sha256": {"en": "0" * 64, "es-MX": "0" * 64}}):
        with pytest.raises(ValueError):
            worker._verify_certificate(prepared.pdf_bytes, **expected, evidence=evidence | changed)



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
