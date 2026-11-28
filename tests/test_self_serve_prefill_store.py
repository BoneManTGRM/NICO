from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nico.self_serve_candidate.pending_intake import PendingIntake
from nico.self_serve_candidate.prefill_store import PREFILL_TTL_SECONDS, SQLITE_SCHEMA, SqlRequesterPrefill


class RequesterPrefillStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "prefill.db"
        self.now = 100
        with sqlite3.connect(self.path) as conn:
            conn.execute(SQLITE_SCHEMA)
        self.intake = PendingIntake("Sample/Project", "Ana Pérez", True, "review-v1", "es-MX")
        self.session = "a" * 43
        self.store().stage(actor_id=11, trusted_session=self.session, intake=self.intake)

    def store(self):
        return SqlRequesterPrefill(lambda: sqlite3.connect(self.path), dialect="sqlite", clock=lambda: self.now)

    def read(self, actor=11, session=None):
        return self.store().consume(actor_id=actor, trusted_session=self.session if session is None else session)

    def test_wrong_actor_or_session_does_not_consume_the_correct_record(self):
        self.assertIsNone(self.read(actor=12))
        self.assertIsNone(self.read(session="b" * 43))
        self.assertIsNone(self.read(actor=True))
        self.assertEqual(self.read(), self.intake)
        self.assertIsNone(self.read())

    def test_only_one_reader_wins_across_connections(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            reads = list(pool.map(lambda _: self.read(), range(2)))
        self.assertEqual(reads.count(self.intake), 1)
        self.assertEqual(reads.count(None), 1)

    def test_expiry_does_not_return_any_intake_and_allows_pruning(self):
        self.now += PREFILL_TTL_SECONDS
        self.assertIsNone(self.read())
        self.assertEqual(self.store().prune_expired(), 1)
        self.assertEqual(self.store().prune_expired(), 0)

    def test_collision_does_not_replace_the_previous_record(self):
        other = PendingIntake("Sample/Other", "Someone Else", False, "review-v1")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store().stage(actor_id=12, trusted_session=self.session, intake=other)
        self.assertEqual(self.read(), self.intake)

    def test_store_never_persists_the_raw_session_handle(self):
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT session_hash, actor_id FROM nico_self_serve_requester_prefill").fetchone()
        self.assertIsInstance(row[0], bytes)
        self.assertEqual(len(row[0]), 32)
        self.assertNotEqual(row[0], self.session.encode())
        self.assertEqual(row[1], 11)


    def test_receipt_resolution_expires_and_does_not_consume(self):
        self.assertIsNone(self.store().resolve_prefill_actor(receipt="unverified"))
        self.assertEqual(self.store().resolve_prefill_actor(receipt=self.session), 11)
        self.assertEqual(self.read(), self.intake)
        self.assertIsNone(self.store().resolve_prefill_actor(receipt=self.session))
        unused = "d" * 43
        self.store().stage(actor_id=12, trusted_session=unused, intake=self.intake)
        self.now += PREFILL_TTL_SECONDS
        self.assertIsNone(self.store().resolve_prefill_actor(receipt=unused))
        self.assertEqual(self.store().prune_expired(), 1)
