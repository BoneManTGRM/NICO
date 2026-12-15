"""Offline transaction and boundary checks. Never open or sign a case."""
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from nico import declared_python_release_v2 as release


class Cursor:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, args=()):
        query = sql.replace(" FOR UPDATE", "").replace("%s", "?")
        self.cursor = self.db.execute(query, args)
        self.rowcount = self.cursor.rowcount

    def fetchone(self):
        return self.cursor.fetchone()


@contextmanager
def authorized(db, pair, purpose, scope):
    with db:
        yield Cursor(db), ("1"*64, datetime.now(UTC) + timedelta(hours=1))


class Intake(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.create_function("clock_timestamp", 0, lambda: datetime.now(UTC).isoformat(" "))
        for sql in release.sessions.outbox.SCHEMA:
            self.db.execute(sql)
        self.enterContext(patch.object(release, "_access", authorized))
        self.pair = (SimpleNamespace(slot="owner"), SimpleNamespace(slot="reviewer"))

    def test_uncommissioned_review_host_rejects_v2(self):
        from scripts import ordinary_reviewer_sessions_v1 as review

        scope = release.grant_scope(release.STEPS[0])[1]
        with patch.object(review, "_RELEASE", None):
            for purpose in release.PURPOSES:
                with self.assertRaises(PermissionError):
                    review._grant(self.pair, purpose, scope, datetime.now(UTC) + timedelta(minutes=1))

    def test_exact_grant_domain_and_rollback(self):
        from scripts import ordinary_reviewer_sessions_v1 as review

        deadline = datetime.now(UTC) + timedelta(minutes=5)
        pair = tuple(SimpleNamespace(session_id=slot, binding=slot, expiry=deadline)
                     for slot in ("owner", "reviewer"))
        # No signatures or registered identities. Check message construction only.
        disabled = review.Release(None, None, "", b"", None, "")
        scope = release.grant_scope(release.STEPS[0])[1]
        from dataclasses import replace
        enabled = replace(disabled, controlled_release_root=release.ROOT)
        with patch.object(review, "_RELEASE", enabled):
            grants = {review._grant(pair, purpose, scope, deadline).grant_id for purpose in release.PURPOSES}
            self.assertEqual(len(grants), len(release.PURPOSES))
            with self.assertRaises(PermissionError):
                review._grant(pair, release.c.POLICY + ".issue", scope, deadline)
        with patch.object(review, "_RELEASE", disabled), self.assertRaises(PermissionError):
            review._grant(pair, release.START, scope, deadline)

    def submit(self, packet=None, index=0, events=None):
        return release.transition(self.db, self.pair, packet, phase=release.STEPS[index], events=events)

    def test_incomplete_and_changed_import(self):
        for value, reason in ((b"", "missing original replay bundle"),
                              (b"wrong", "changed original replay bundle")):
            with self.assertRaisesRegex(ValueError, reason):
                self.submit(release.Package(Path("."), value, b"", None))
        self.assertEqual(self.db.execute("SELECT count(*) FROM nico_review_heads").fetchone(), (0,))

    def test_interrupted_import_then_exact_retry(self):
        self.db.execute("""CREATE TRIGGER interrupt BEFORE UPDATE ON nico_review_heads
                         BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with patch.object(release, "_verify", return_value={}):
            with self.assertRaises(sqlite3.IntegrityError):
                self.submit()
            for table in ("nico_review_heads", "nico_review_decisions"):
                self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,))
            self.db.execute("DROP TRIGGER interrupt")
            first = self.submit()
            self.assertEqual(self.submit(), first)
            self.assertEqual(first.required, release.NEXT[1])
            self.assertEqual(self.db.execute("SELECT count(*) FROM nico_review_decisions").fetchone(), (1,))
            self.db.execute("UPDATE nico_review_decisions SET receipt='other'")
            with self.assertRaisesRegex(ValueError, "conflicting"):
                self.submit()

    def test_premature_release_is_inert(self):
        events = release.q.Evidence(b"unsigned", b"premature", b"premature")
        with patch.object(release.q, "qualify", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "premature custody"):
                self.submit(index=1, events=events)
            with self.assertRaisesRegex(ValueError, "missing original replay bundle"):
                self.submit(index=3, events=events)

    def test_unverified_signature_never_advances_import(self):
        class Reject:
            def authenticate(self, raw):
                raise PermissionError("invalid signature")

        plan = {"cases": {"conforming": {"source_sha256": "a"*64, "witness_blob": "b"*40}}}
        events = release.q.Evidence(b"unsigned", b"", b"")
        with patch.object(release, "_verify", return_value=plan), patch.object(release.q, "_CUSTODY", Reject()):
            first = self.submit()
            with self.assertRaisesRegex(ValueError, "unverified signed natural-source attestation"):
                self.submit(index=1, events=events)
            self.assertEqual(first, self.submit())
