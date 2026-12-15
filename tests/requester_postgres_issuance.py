"""HTTP issuance contract called by the existing opt-in PostgreSQL proof only."""
import asyncio
from functools import partial
import json
from multiprocessing import get_context

import pytest

from nico import declared_python_policy_v1 as declared
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.final_score_delivery_v1 import require_final_seven_controls
from nico.self_serve_candidate import issuer_policy, report_issuance
from nico.self_serve_candidate.bilingual_seal import read_edition
from nico.self_serve_candidate.download_binding import Edition, Principal, private_download
from nico.self_serve_candidate.issuer_worker import native_issuer_client
from nico.self_serve_candidate.sealed_readback import SealedPdf
from scripts.postgres_self_serve_candidate_proof import connect, fixture_report_store, require_fixture_schema
from tests import test_self_serve_report_issuance as issuance


def _read_pending(schema, bound, seals):
    """Read only the state committed by a successful native preparation."""
    require_fixture_schema(schema)
    with connect(schema) as db, db.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SELECT state, authority_json, seals_json FROM nico_self_serve_report_grants "
                    "WHERE run_id=%s AND revision=%s", (bound.run_id, bound.revision))
        row, = cur.fetchall()
        assert row[0] == "prepared" and json.loads(row[2]) == seals
        for locale, seal in seals.items():
            content = read_edition(cur, dialect="postgres", run_id=bound.run_id, revision=bound.revision,
                                   locale=locale, expected=SealedPdf(seal["sha256"], seal["size"]))
            issuance.assert_pdf(content, seal, locale)
        return row


def _restart_without_adoption(schema, run_id, seals):
    """A fresh issuer sees the old pending grant and has no scoring approval."""
    reports = fixture_report_store(schema)
    assert declared._ADOPTED is None and declared._QUALIFIED is None
    policy = issuer_policy.current_native_policy()
    service = ComprehensiveRunService(ComprehensiveRunStore(partial(connect, schema), dialect="postgres"), {})
    record = service.load_read_only(run_id)
    principal = Principal("https://github.com", str(policy.recipient_actor_id))
    bound = reports.bound_run(run_id, principal)
    assert policy.matches(bound)
    before = _read_pending(schema, bound, seals)
    with pytest.raises(ValueError, match="^ordinary_final_seven_controls_required$"):
        require_final_seven_controls(record)
    with pytest.raises(ValueError, match="^ordinary_final_seven_controls_required$"):
        reports.prepared_pair(record=record, recipient=principal, policy=policy)

    async def refuse():
        url = "/internal/requester-reports/" + run_id + "/"
        async with native_issuer_client(issuance.issuer_app(service, reports)) as client:
            intent = await issuance.issuance_intent(client, url, policy, record)
            for action in ("prepare", "read-en", "read-es-MX", "activate"):
                payload = intent | {"editions": seals} if action == "activate" else intent
                response = await client.post(url + action, json=payload)
                assert response.status_code == 409 and response.json() == {"reason": "issuance_unavailable"}
                issuance.assert_private(reports, bound)

    asyncio.run(refuse())
    assert _read_pending(schema, bound, seals) == before


async def verify_approved_pair(schema, service, reports, policy, record, pending_checks, active_checks):
    require_fixture_schema(schema)
    selection = declared._ADOPTED
    assert reports is selection.report_store and reports.dialect == "postgres" and not reports.pilot
    run_id = record["identity"]["run_id"]
    snapshot = record["stage_results"]["immutable_repository_snapshot"]["snapshot"]
    assert selection.run.run_id == run_id and selection.run.snapshot_tree_sha == snapshot["tree_sha"]
    assert selection.run.commit_sha == snapshot["commit_sha"] == policy.commit_sha == record["identity"]["commit_sha"]
    assert selection.run.evidence_ledger_id == record["identity"]["evidence_ledger_id"]
    principal = Principal("https://github.com", str(policy.recipient_actor_id))
    bound = reports.bound_run(run_id, principal)
    url = "/internal/requester-reports/" + run_id + "/"
    require_final_seven_controls(record)
    async with native_issuer_client(issuance.issuer_app(service, reports)) as client:
        intent = await issuance.issuance_intent(client, url, policy, record)
        prepared = await client.post(url + "prepare", json=intent)
        assert prepared.status_code == 200, prepared.text
        assert prepared.json()["human_reviewed"] is False
        seals = prepared.json()["editions"]
        assert set(seals) == {"en", "es-MX"} and seals["en"]["sha256"] != seals["es-MX"]["sha256"]
        issuance.assert_private(reports, bound)
        pending = _read_pending(schema, bound, seals)
        originals = {}
        for locale, seal in seals.items():
            response = await client.post(url + "read-" + locale, json=intent)
            assert response.status_code == 200 and response.headers["Content-Language"] == locale
            issuance.assert_pdf(response.content, seal, locale)
            originals[locale] = response.content

        # Only pass selectors and expected hashes. Never pass the adoption,
        # bytes, a grant or a database connection to the restored issuer.
        child = get_context("spawn").Process(target=_restart_without_adoption, args=(schema, run_id, seals))
        child.start()
        child.join(30)
        if child.is_alive():
            child.terminate()
            child.join()
            raise AssertionError("pending-pair readback timed out")
        assert child.exitcode == 0

        expected = {key: SealedPdf(v["sha256"], v["size"]) for key, v in seals.items()}
        pending_checks(expected)
        with pytest.MonkeyPatch.context() as blocked:
            blocked.setattr(issuance.ordinary, "_canonical_review_queue_register", lambda _: ({}, {}))
            assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
            issuance.assert_private(reports, bound)

        def no_render(*args, **kwargs):
            raise AssertionError("Existing approved bytes must be reused")

        with pytest.MonkeyPatch.context() as retry:
            retry.setattr(report_issuance, "_sealed_pair", no_render)
            repeated = await client.post(url + "prepare", json=intent)
            assert repeated.status_code == 200 and repeated.json()["editions"] == seals
            wrong = {**seals, "en": seals["es-MX"]}
            assert (await client.post(url + "activate", json=intent | {"editions": wrong})).status_code == 409
            issuance.assert_private(reports, bound)
            assert _read_pending(schema, bound, seals) == pending
            approved = await client.post(url + "activate", json=intent | {"editions": seals})
            assert approved.status_code == 200 and approved.json() == {"state": "active", "human_reviewed": False}
        active_checks(expected)
        for locale, seal in seals.items():
            blob = private_download(principal, Edition(run_id, locale), store=reports.for_authorized_run(bound))
            assert blob.headers["Content-Language"] == locale
            assert "no-store" in blob.headers["Cache-Control"]
            assert blob.content == originals[locale]
            issuance.assert_pdf(blob.content, seal, locale)
        revoked = await client.post(url + "revoke", json={"revision": record["revision"]})
        assert revoked.status_code == 200
        assert (await client.post(url + "activate", json=intent | {"editions": seals})).status_code == 409
        issuance.assert_private(reports, bound)
