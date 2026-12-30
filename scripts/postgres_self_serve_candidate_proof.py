"""Exact #1917 primitives on the existing synthetic loopback fixture only."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier
from time import time
from uuid import uuid4

FIXTURE = "postgresql://nico:nico@127.0.0.1:5432/nico"
RUN = "comprun_" + "1" * 32
from nico.self_serve_candidate import bilingual_seal, oauth_state, oauth_state_store, sealed_readback, run_identity, pending_intake
from nico.self_serve_candidate import issuer_policy, prefill_store, report_store, runtime_mount
from scripts import requester_report_schema


def pin_sources():
    root = Path(__file__).resolve().parents[1]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, timeout=5).decode().strip()
    if os.environ.get("GITHUB_ACTIONS") == "true" and revision != os.environ.get("GITHUB_SHA"):
        raise RuntimeError("candidate_checkout_revision_mismatch")
    from tests import requester_issuance_fixture
    for module in (requester_issuance_fixture, bilingual_seal, oauth_state, oauth_state_store, sealed_readback, run_identity, pending_intake,
                   issuer_policy, prefill_store, report_store, runtime_mount, requester_report_schema):
        path = Path(module.__file__).resolve()
        relative = path.relative_to(root).as_posix()
        original = subprocess.check_output(["git", "show", f"HEAD:{relative}"], cwd=root, timeout=5)
        if path.read_bytes() != original:
            raise RuntimeError("candidate_source_not_checked_out_revision")
    return revision


def connect(schema):
    import psycopg
    return psycopg.connect(FIXTURE, hostaddr="127.0.0.1", sslmode="disable",
                           connect_timeout=3, options=f"-csearch_path={schema} -clock_timeout=5000 -cstatement_timeout=10000")


def fixture():
    test = [("en", b"%PDF-synthetic-english"), ("es-MX", b"%PDF-synthetic-spanish")]
    return tuple(bilingual_seal.RetainedEdition(lang, sealed_readback.SealedPdf(sha256(raw).hexdigest(), len(raw)), raw)
                 for lang, raw in test)


def readback(schema):
    with connect(schema) as conn, conn.cursor() as cursor:
        for edition in fixture():
            observed = bilingual_seal.read_edition(cursor, dialect="postgres", run_id=RUN, revision=2,
                                                  locale=edition.locale, expected=edition.binding)
            if observed != edition.content:
                raise RuntimeError("independent_exact_readback_failed")
        print("independent bilingual exact-byte readback passed")


class Proof(unittest.TestCase):
    def setUp(self):
        self.schema = "nico_1917_proof_" + uuid4().hex
        with connect(self.schema) as conn:
            conn.execute("CREATE SCHEMA " + self.schema)
            conn.execute(oauth_state_store.POSTGRES_SCHEMA)
            conn.execute(bilingual_seal.POSTGRES_SCHEMA)

    def test_report_schema_migration_preserves_bytes_and_revocations(self):
        from psycopg import sql

        empty_schema = "nico_1917_proof_" + uuid4().hex
        with connect(self.schema) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(empty_schema)))
            with conn.cursor() as cur:
                bilingual_seal.stage_bilingual(cur, dialect="postgres", run_id=RUN, revision=2, editions=fixture())
        for schema in (empty_schema, self.schema):
            with self.subTest(schema=schema), connect(schema) as conn:
                conn.autocommit = True
                conn.execute(requester_report_schema.migration_sql())
                report_store.RequesterReportStore(lambda: connect(schema), dialect="postgres").verify_schema()
                self.assertEqual(conn.execute("SELECT count(*) FROM nico_self_serve_report_grants").fetchone(), (0,))
                conn.execute("INSERT INTO nico_self_serve_report_grants VALUES (%s, 2, 'revoked', '{}', '{}')", (RUN,))
                conn.execute(requester_report_schema.migration_sql())
                self.assertEqual(conn.execute("SELECT state FROM nico_self_serve_report_grants").fetchall(), [("revoked",)])
                if schema == empty_schema:
                    self.assertEqual(conn.execute("SELECT count(*) FROM nico_self_serve_retained_editions").fetchone(), (0,))
                else:
                    with conn.cursor() as cur:
                        for edition in fixture():
                            self.assertEqual(bilingual_seal.read_edition(cur, dialect="postgres", run_id=RUN,
                                             revision=2, locale=edition.locale, expected=edition.binding), edition.content)

    def test_report_schema_migration_rolls_back_for_incompatible_legacy_table(self):
        from psycopg import errors

        with connect(self.schema) as conn:
            conn.autocommit = True
            # This legacy lookalike lacks the unique key for immutable editions.
            conn.execute("ALTER TABLE nico_self_serve_retained_editions "
                         "DROP CONSTRAINT nico_self_serve_retained_editions_pkey")
            with self.assertRaises(errors.InvalidColumnReference):
                conn.execute(requester_report_schema.migration_sql())
            conn.execute("ROLLBACK")
            self.assertEqual(conn.execute("SELECT to_regclass('nico_self_serve_report_grants')").fetchone(), (None,))

    def test_authorized_issuer_discovery_and_retained_pair_retry(self):
        from psycopg.errors import LockNotAvailable
        from tempfile import TemporaryDirectory
        from pytest import MonkeyPatch
        from tests.requester_issuance_fixture import LocalScans, finish
        from nico.self_serve_candidate import report_issuance as issue
        from nico.source_acquisition_truth import _digest
        scans = LocalScans(self.enterContext(TemporaryDirectory()), self.enterContext(MonkeyPatch.context()))
        from nico.comprehensive_orchestration_contract import COMPREHENSIVE_STAGES
        from nico.comprehensive_run_record import apply_comprehensive_stage_result, create_comprehensive_run_record
        from nico.comprehensive_run_store import ComprehensiveRunStore, _public_intake_payload_sha256
        from nico.self_serve_candidate.download_binding import DownloadUnavailable, Principal

        def connection():
            return connect(self.schema)

        canonical = ComprehensiveRunStore(connection, dialect="postgres")
        canonical.ensure_schema()
        with connection() as conn:
            conn.execute(report_store.GRANT_SCHEMA)
        reports = report_store.RequesterReportStore(connection, dialect="postgres")
        policy = issuer_policy.IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", app_id=2,
                                           installation_id=3, repository_id=4, recipient_actor_id=1, commit_sha="a" * 40)

        def reserve(index, *, actor=1, installation=3, terminal=True, accept=True, namespace="5251",
                    commit=policy.commit_sha):
            run_id = f"comprun_{namespace}{index:028x}"
            identity = dict(run_id=run_id, repository="Fixture/Repository", customer_id=f"github-user-{actor}",
                            project_id="github-repository-4")
            record = create_comprehensive_run_record(**identity, authorized=True, commit_sha=commit,
                                                     evidence_ledger_id=f"fixture-{index}")
            if index == 0 and namespace == "5251":
                record = finish(canonical, canonical.create(record), scans, "synthetic-" + run_id)
            elif terminal:
                for stage in COMPREHENSIVE_STAGES:
                    record = apply_comprehensive_stage_result(record, stage_id=stage, result={"status": "complete"})
            if index != 0 or namespace != "5251":
                canonical.create(record)
            binding = dict(actor_id=actor, app_id=2, installation_id=installation, repository_id=4,
                           source_commit=commit, request_sha256="sha256:" + "a" * 64)
            payload = dict(**identity, provider="github", requester_binding=binding)
            lease = canonical.reserve_public_intake(run_id=run_id, request_sha256=_public_intake_payload_sha256(payload),
                                                    payload=payload, updated_at=record["updated_at"])
            if accept:
                self.assertTrue(canonical.complete_public_intake(run_id=run_id, lease_id=lease["lease_id"],
                                commit_sha=commit, updated_at=record["updated_at"]))
            return record

        eligible = [reserve(i) for i in range(17)]
        for index in range(17):
            reserve(index, namespace="0000")
        reserve(17, actor=9)
        reserve(18, installation=9)
        reserve(19, terminal=False)
        reserve(20, accept=False)
        later_revision = reserve(21, commit="b" * 40)
        run_ids = [record["identity"]["run_id"] for record in eligible]

        def discover():
            first = reports.candidate_page(policy, None)
            items = first["runs"]
            if first["next_after"]:
                second = reports.candidate_page(policy, first["next_after"])
                self.assertIsNone(second["next_after"])
                items += second["runs"]
            return [item["run_id"] for item in items]

        self.assertEqual(discover(), run_ids)
        standing = issuer_policy.IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v2", app_id=2,
                                              installation_id=3, repository_id=4, recipient_actor_id=1,
                                              commit_source="accepted_request")
        first = reports.candidate_page(standing, None)
        second = reports.candidate_page(standing, first["next_after"])
        self.assertIsNone(second["next_after"])
        self.assertEqual([(row["run_id"], row["commit_sha"]) for row in first["runs"] + second["runs"]],
                         [(record["identity"]["run_id"], record["identity"]["commit_sha"])
                          for record in [*eligible, later_revision]])
        principal = Principal("https://github.com", str(policy.recipient_actor_id))
        issuer = dict(record=eligible[0], recipient=principal, policy=policy)
        record = eligible[0]
        intent = dict(expected_artifact_identity=issue.review_artifact_identity(record),
                      automated_authorization_confirmed=True, exact_artifact_confirmed=True,
                      automated_disclosure_confirmed=True)
        issue.ordinary.require_automated_delivery_authorization(record, intent)

        def verified():
            scores = issue._verify_automatic_report(record, canonical)
            return scores, _digest(["nico.prepared-seven.v1", run_ids[0], record["revision"],
                                    record["integrity_sha256"], scores])

        scores, pin = verified()
        editions = issue._sealed_pair(record, intent, verified_scores=scores)
        seals = {edition.locale: edition.binding for edition in editions}
        sources = {edition.locale: edition.source_pdf_sha256 for edition in editions}
        self.assertEqual(set(sources), {"en", "es-MX"})
        self.assertEqual(len(set(sources.values())), 2)
        public_seals = {lang: {"sha256": seal.sha256_hex, "size": seal.size} for lang, seal in seals.items()}
        self.assertEqual(reports.prepare_pair(**issuer, render=lambda: editions, score_pin=pin), public_seals)
        self.assertEqual(reports.prepare_pair(**issuer, render=lambda: self.fail("rerender"),
                                              score_pin=pin), public_seals)
        self.assertEqual(discover(), run_ids)
        for edition in editions:
            saved = reports.read_prepared(**issuer, locale=edition.locale)
            self.assertEqual((saved.locale, saved.binding, saved.content),
                             (edition.locale, edition.binding, edition.content))
            self.assertEqual(issue._verify_certificate(
                saved.content, locale=saved.locale, run_id=run_ids[0], repository=record["identity"]["repository"],
                commit_sha=policy.commit_sha, require_disclosure=True), sources[saved.locale])
        self.assertEqual(verified(), (scores, pin))
        activate = dict(expected=seals, printed_sources=sources, score_pin=pin)
        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(**issuer, **activate)
        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(record=eligible[0], recipient=principal, expected=seals)

        def check_policy_while_locked(allowed):
            # A separate transaction cannot acquire the grant row during the
            # last authority check. A false decision leaves both editions private.
            with self.assertRaises(LockNotAvailable), connection() as other:
                other.execute("SELECT state FROM nico_self_serve_report_grants "
                              "WHERE run_id=%s AND revision=%s FOR UPDATE NOWAIT",
                              (run_ids[0], eligible[0]["revision"]))
            return allowed

        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(**issuer, **activate, authorize=lambda: check_policy_while_locked(False))
        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(**issuer, **activate, authorize=lambda: 1)
        self.assertEqual(reports.available_locales(reports.bound_run(run_ids[0], principal)), [])
        reports.activate_pair(**issuer, **activate, authorize=lambda: check_policy_while_locked(True))
        # Activation consumes the draft pins. No second activation of the active pair.
        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(**issuer, **activate, authorize=lambda: True)
        self.assertEqual(reports.available_locales(reports.bound_run(run_ids[0], principal)), ["en", "es-MX"])
        self.assertEqual(discover(), run_ids[1:])
        self.assertTrue(reports.revoke_pair(run_id=run_ids[0], revision=eligible[0]["revision"]))
        self.assertEqual(discover(), run_ids[1:])
        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(**issuer, **activate, authorize=lambda: True)
        # A native issuer must not adopt a pair prepared under the legacy authority.
        reports.prepare_pair(record=eligible[1], recipient=principal, editions=editions)
        with self.assertRaises(DownloadUnavailable):
            reports.activate_pair(record=eligible[1], recipient=principal, policy=policy,
                                  **activate, authorize=lambda: True)

    def test_bilingual_rollback_restart_readback_and_duplicate(self):
        def stage(conn):
            with conn.cursor() as c:
                bilingual_seal.stage_bilingual(c, dialect="postgres", run_id=RUN, revision=2, editions=fixture())
        with connect(self.schema) as conn:
            stage(conn)
            conn.rollback()
        with connect(self.schema) as conn:
            count = conn.execute("SELECT count(*) FROM nico_self_serve_retained_editions").fetchone()[0]
            self.assertEqual(count, 0)
            stage(conn)
        import psycopg
        with self.assertRaises(psycopg.errors.UniqueViolation), connect(self.schema) as conn:
            stage(conn)
        self.assertEqual(subprocess.run([sys.executable, __file__, "--read", self.schema], timeout=15,
                                        text=True, capture_output=True, check=True).stdout.strip(),
                         "independent bilingual exact-byte readback passed")

    def test_state_single_transaction_winner(self):
        def flow(clock):
            store = oauth_state_store.SqlOAuthStateStore(lambda: connect(self.schema), dialect="postgres")
            return oauth_state.GithubAppFlow(store, configured_redirect="https://nico.example/oauth/callback", clock=clock)
        actor = "a" * 43
        draft = pending_intake.PendingIntake("Example/Project", "María Núñez", True, "ordinary-v1")
        pending = flow(lambda: 100).begin(trusted_browser_binding=actor, intake=draft)
        def consume(f, browser):
            return f.consume(state=pending["state"], trusted_browser_binding=browser)
        self.assertIsNone(consume(flow(lambda: 101), "b" * 43))
        barrier = Barrier(2)
        def compete(_):
            barrier.wait(timeout=5)
            return consume(flow(lambda: 102), actor)
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [value for value in pool.map(compete, range(2)) if value is not None]
            self.assertEqual(len(winners), 1)
            self.assertEqual(winners[0].intake, draft)
        self.assertIsNone(consume(flow(lambda: 103), actor))


    def test_requester_runtime_prunes_both_tables_without_removing_live_rows(self):
        with connect(self.schema) as conn:
            conn.execute(prefill_store.POSTGRES_SCHEMA)
        now = time()
        factory = lambda: connect(self.schema)
        intake = pending_intake.PendingIntake("Example/Project", "Fixture Author", True, "ordinary-v1")
        callback = "https://nico.example/requester/self-serve/callback"
        for stamp, handle in ((now - 600, "a" * 43), (now, "b" * 43)):
            state = oauth_state.GithubAppFlow(
                oauth_state_store.SqlOAuthStateStore(factory, dialect="postgres"),
                configured_redirect=callback, clock=lambda: stamp,
            )
            state.begin(trusted_browser_binding=handle, intake=intake)
            prefill_store.SqlRequesterPrefill(factory, dialect="postgres", clock=lambda: stamp).stage(
                actor_id=42, trusted_session=handle, intake=intake,
            )
        worker = runtime_mount._Retention(oauth_state_store.SqlOAuthStateStore(factory, dialect="postgres"),
                                          prefill_store.SqlRequesterPrefill(factory, dialect="postgres", clock=time))
        worker.prune()
        with connect(self.schema) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM nico_self_serve_oauth_pending").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT count(*) FROM nico_self_serve_requester_prefill").fetchone()[0], 1)
        self.assertEqual(worker.prefill_store.resolve_prefill_actor(receipt="b" * 43), 42)
        self.assertIsNone(worker.prefill_store.resolve_prefill_actor(receipt="a" * 43))

    def test_prefill_single_read_and_expired_cleanup(self):
        with connect(self.schema) as conn:
            conn.execute(prefill_store.POSTGRES_SCHEMA)

        def store(now):
            return prefill_store.SqlRequesterPrefill(
                lambda: connect(self.schema), dialect="postgres", clock=lambda: now,
            )

        intake = pending_intake.PendingIntake("Example/Project", "María Núñez", True, "ordinary-v1", "es-MX")
        session = "c" * 43
        abandoned = "d" * 43
        store(100).stage(actor_id=11, trusted_session=session, intake=intake)
        store(100).stage(actor_id=11, trusted_session=abandoned, intake=intake)
        self.assertEqual(store(101).resolve_prefill_actor(receipt=session), 11)
        self.assertIsNone(store(101).consume(actor_id=12, trusted_session=session))
        self.assertIsNone(store(101).consume(actor_id=11, trusted_session="e" * 43))

        barrier = Barrier(2)
        def compete(_):
            barrier.wait(timeout=5)
            return store(102).consume(actor_id=11, trusted_session=session)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(compete, range(2)))
        self.assertEqual(results.count(intake), 1)
        self.assertEqual(results.count(None), 1)
        self.assertIsNone(store(103).consume(actor_id=11, trusted_session=session))
        self.assertIsNone(store(103).resolve_prefill_actor(receipt=session))

        cleanup = store(100 + prefill_store.PREFILL_TTL_SECONDS)
        self.assertIsNone(cleanup.consume(actor_id=11, trusted_session=abandoned))
        self.assertIsNone(cleanup.resolve_prefill_actor(receipt=abandoned))
        self.assertEqual(cleanup.prune_expired(), 1)
        self.assertEqual(cleanup.prune_expired(), 0)


if __name__ == "__main__":
    revision = pin_sources()
    if sys.argv[1:] == ["--check-source"]:
        print(f"Exact source verified at {revision}; PostgreSQL not exercised")
    elif (os.environ.get("NICO_1917_SYNTHETIC_POSTGRES") != "1"
          or os.environ.get("NICO_TEST_DATABASE_URL") != FIXTURE):
        raise SystemExit("Select the existing loopback synthetic fixture explicitly; no connection attempted")
    elif len(sys.argv) == 3 and sys.argv[1] == "--read":
        import re
        if not re.fullmatch(r"nico_1917_proof_[0-9a-f]{32}", sys.argv[2]):
            raise SystemExit("Invalid synthetic schema")
        readback(sys.argv[2])
    else:
        unittest.main()
