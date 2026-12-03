"""Read the current commissioned NICO proof and copy only its canonical intake into test SQL."""
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3

import pytest

from scripts.owned_requester_proof_preflight import FIXTURE, commissioned_source, verify
from tests.test_requester_worker_recovery import workers


@dataclass(frozen=True)
class OwnedAssessment:
    record: dict
    reservation: dict

    def copy_to(self, target, *, dialect="sqlite"):
        # Only the transport copy receives grants, session rows and corruption tests.
        from nico.comprehensive_run_store import ComprehensiveRunStore
        from nico.comprehensive_run_service import ComprehensiveRunService

        if dialect == "sqlite" and isinstance(target, Path) and target.is_file():
            storage = ComprehensiveRunStore(lambda: sqlite3.connect(target), dialect="sqlite")
        elif dialect == "postgres" and isinstance(target, str) and re.fullmatch(r"requester_proof_[0-9a-f]{32}", target):
            from scripts.postgres_self_serve_candidate_proof import connect
            storage = ComprehensiveRunStore(lambda: connect(target), dialect="postgres")
        else:
            raise ValueError("private_requester_transport_store_required")
        identity = self.record["identity"]
        run_id = identity["run_id"]
        service = ComprehensiveRunService(storage, {})
        storage.create(self.record)
        lease = service.reserve_public_intake(
            run_id=run_id, request_sha256=self.reservation["request_sha256"],
            payload=self.reservation["payload"],
        )
        assert service.complete_public_intake(
            run_id=run_id, lease_id=lease["lease_id"], commit_sha=identity["commit_sha"],
        )
        assert storage.load_without_maintenance(run_id) == self.record
        copied = storage.load_public_intake(run_id)
        for key in ("run_id", "status", "accepted_commit_sha", "request_sha256", "payload"):
            assert copied[key] == self.reservation[key]

    def provider_scope(self):
        binding = self.reservation["payload"]["requester_binding"]
        return dict(owner=binding["actor_id"], app=binding["app_id"], installation=binding["installation_id"],
                    repository_id=binding["repository_id"], repository=self.record["identity"]["repository"],
                    commit=self.record["identity"]["commit_sha"])


def load_owned_assessment():
    """Fail before opening storage unless the exact owned workflow commissioned this proof."""
    run_number = os.environ.get("GITHUB_RUN_ID", "")
    if (os.environ.get("NICO_COMMISSIONED_OWNED_REQUESTER_PROOF") != "1"
            or not re.fullmatch(r"[1-9][0-9]{0,19}", run_number)
            or any(key.startswith("PG") for key in os.environ)):
        raise ValueError("owned_requester_assessment_required")
    sha, tree = os.environ["PROOF_SHA"], os.environ["PROOF_TREE"]
    verify(Path(os.environ["GITHUB_WORKSPACE"]), sha, tree)

    import psycopg
    from nico.comprehensive_run_store import ComprehensiveRunStore
    from nico.self_serve_candidate.run_identity import new_requester_run_id
    from scripts.owned_requester_evidence_readback import readback

    source = commissioned_source()
    # Same original reservation as owned_requester_evidence_job.proof. Never accept a
    # caller-selected run ID, source, record, storage locator or observation.
    intent = f"owned-nico-ci:{run_number}:{sha}:{tree}:{source.repository_id}:{source.commit}:{source.tree}"
    run_id = new_requester_run_id(sha256(intent.encode("ascii")).digest())
    store = ComprehensiveRunStore(
        lambda: psycopg.connect(FIXTURE, options="-c default_transaction_read_only=on"), dialect="postgres",
    )
    reservation = store.load_public_intake(run_id)
    if not reservation:
        raise ValueError("owned_requester_reservation_missing")
    record = readback(run_id, reservation["request_sha256"], source.commit, source.tree)
    if store.load_public_intake(run_id) != reservation:
        raise ValueError("owned_requester_reservation_changed")
    return OwnedAssessment(record, reservation)


@pytest.fixture
def owned():
    original = load_owned_assessment()
    yield original
    if load_owned_assessment() != original:
        raise ValueError("owned_requester_assessment_changed_during_transport")


def test_worker_recovers_prepared_and_ambiguous_activation_failures(tmp_path, monkeypatch, owned):
    from tests.test_requester_issuer_worker import _check_worker_issuance

    _check_worker_issuance(tmp_path, monkeypatch, owned=owned)


def test_nico_activates_only_the_exact_prepared_pair(tmp_path, monkeypatch, owned):
    from tests.test_self_serve_report_issuance import _check_private_issuance

    _check_private_issuance(tmp_path, monkeypatch, owned=owned)


def test_requester_reads_progress_and_only_active_exact_bilingual_editions(owned, workers):
    from nico.comprehensive_review_decision_v1 import review_artifact_identity
    from nico.self_serve_candidate.report_issuance import _sealed_pair
    from contextlib import closing
    from functools import partial
    from nico.self_serve_candidate.download_binding import Principal
    from nico.self_serve_candidate.report_store import RequesterReportStore
    from tests.test_requester_worker_recovery import (
        DIALECT, _browser, _connect, _durable_counts, _provider_change, _recover, _statement,
    )
    from tests.test_self_serve_report_issuance import INCOMPLETE_PARENT, ordinary_delivery_evidence_complete

    owned.copy_to(workers.path, dialect=DIALECT)
    record = owned.record
    run_id = record["identity"]["run_id"]
    scope = owned.provider_scope()
    first, second = workers.start(provider_scope=scope), workers.start(provider_scope=scope)
    workers.worker = second
    connect = partial(_connect, workers.path)
    with _browser(workers) as browser:
        progress = _recover(browser, "progress", run_id)
        assert progress.status_code == 200 and progress.json()["available_locales"] == []
        assert record["terminal"] is True
        assert second.submit(ordinary_delivery_evidence_complete, record).result(timeout=45), INCOMPLETE_PARENT

        def download(locale):
            return browser.post("download", json={"run_id": run_id, "locale": locale})

        pair = _sealed_pair(record, {
            "expected_artifact_identity": review_artifact_identity(record),
            "automated_authorization_confirmed": True, "exact_artifact_confirmed": True,
            "automated_disclosure_confirmed": True,
        }, pilot=False)
        assert len(pair) == 2 and {e.locale for e in pair} == {"en", "es-MX"}
        editions = sorted(pair, key=lambda e: e.locale)
        reports = RequesterReportStore(connect, dialect=DIALECT)
        issuer = {"record": record, "recipient": Principal("https://github.com", str(scope["owner"]))}
        reports.prepare_pair(**issuer, editions=tuple(editions))
        assert download("en").status_code in (403, 404)
        reports.activate_pair(**issuer, expected={e.locale: e.binding for e in editions})
        for edition in editions:
            answer = download(edition.locale)
            assert answer.status_code == 200, answer.text[:100]
            assert answer.content == edition.content
            assert answer.headers["content-language"] == edition.locale
            assert answer.headers["content-type"] == "application/pdf"
            assert "no-store" in answer.headers["cache-control"]
        # Independent worker without an OAuth token must never serve from the shared session alone.
        workers.worker = first
        assert download("en").status_code == 401
        assert _recover(browser, "download", run_id, locale="en", code="colleague").status_code in (403, 404)
        workers.worker.submit(_provider_change, advance_clock=86400, head="ef" * 20).result(timeout=45)
        recovered_pdf = _recover(browser, "download", run_id, locale="es-MX")
        assert recovered_pdf.status_code == 200
        assert recovered_pdf.content == editions[1].content

        def set_bytes(content):
            with closing(connect()) as conn:
                conn.execute(_statement("UPDATE nico_self_serve_retained_editions SET content=? WHERE run_id=? AND locale='en'"),
                             (content, run_id))
                conn.commit()

        set_bytes(editions[1].content)
        assert _recover(browser, "download", run_id, locale="en").status_code in (403, 404)
        set_bytes(editions[0].content)
        workers.worker.submit(_provider_change, revoked=True).result(timeout=45)
        assert _recover(browser, "download", run_id, locale="en").status_code in (403, 404)
        workers.worker.submit(_provider_change).result(timeout=45)
        # Changing the retained grant's authoritative revision fails closed even
        # when recipient, repository, and bytes still match.
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET revision=revision+1 WHERE run_id=?"), (run_id,))
            conn.commit()
        assert _recover(browser, "download", run_id, locale="es-MX").status_code in (403, 404)
        with closing(connect()) as conn:
            conn.execute(_statement("UPDATE nico_self_serve_report_grants SET revision=revision-1 WHERE run_id=?"), (run_id,))
            conn.commit()
        assert reports.revoke_pair(run_id=run_id, revision=record["revision"])
        assert _recover(browser, "download", run_id, locale="es-MX").status_code in (403, 404)
        assert _durable_counts(workers.path)[:2] == ([(run_id,)], [(run_id, 1)])
