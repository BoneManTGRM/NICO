import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.requester_scoped_startup import APP_ID, CLOSED_FLAGS, PINNED, POLICY, RAW, prepare
from nico.self_serve_candidate.issuer_policy import current_native_policy


class RequesterScopedStartupTests(unittest.TestCase):
    argv = ["uvicorn", "nico.api.specialist_ship_ready_bootstrap:app", "--workers", "1"]
    document = dict(policy="ordinary-zero-review-en-es-MX-v1", app_id=123, recipient_actor_id=1,
                    installation_id=2, repository_id=3, commit_sha="a" * 40)
    configured = {APP_ID: "123", PINNED: "1", **dict.fromkeys(CLOSED_FLAGS, "1")}

    def test_default_suppresses_access_logs_and_keeps_existing_policy_file(self):
        config = {POLICY: "/retained/operator-file", "NICO_REQUESTER_PREFILL_ENABLED": "0"}
        self.assertEqual(prepare(self.argv, config), ([*self.argv, "--no-access-log"], config))

    def test_two_boots_and_authority_withdrawal(self):
        with tempfile.TemporaryDirectory() as root:
            first_file = None
            for _ in range(2):
                args, env = prepare(self.argv, self.configured | {RAW: json.dumps(self.document)}, root)
                self.assertEqual(args, [*self.argv, "--no-access-log"])
                self.assertNotIn(RAW, env)
                self.assertEqual([env[name] for name in CLOSED_FLAGS], ["1"] * len(CLOSED_FLAGS))
                path = Path(env[POLICY])
                self.assertNotEqual(path, first_file)
                first_file = path
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                with patch.dict(os.environ, env, clear=True):
                    self.assertEqual(current_native_policy(pilot=True).commit_sha, "a" * 40)
                    path.unlink()
                    self.assertIsNone(current_native_policy(pilot=True))

    def test_invalid_configuration_fails_closed_without_files(self):
        values = (
            {RAW: ""},
            {RAW: "{"},
            {RAW: '{"app_id": 1, "app_id": 2}'},
            {RAW: "[" * 1000 + "]" * 1000},
            {RAW: "x" * 4097},
            {RAW: json.dumps(self.document | {"app_id": 9})},
            {RAW: json.dumps(self.document | {"commit_sha": None})},
            {RAW: json.dumps((self.document | dict(policy="ordinary-zero-review-en-es-MX-v2", commit_source="accepted_request", commit_sha=None)))},
            {RAW: json.dumps(self.document), POLICY: "/alternate-policy"},
            {RAW: json.dumps(self.document), PINNED: "0"},
            {RAW: json.dumps(self.document), "NICO_REQUESTER_PILOT_ONLY": "1"},
        )
        with tempfile.TemporaryDirectory() as root:
            for settings in values:
                with self.subTest(settings=settings):
                    args, env = prepare(self.argv, self.configured | settings, root)
                    self.assertEqual(args, [*self.argv, "--no-access-log"])
                    self.assertNotIn(RAW, env)
                    self.assertNotIn(POLICY, env)
                    self.assertEqual([env[name] for name in CLOSED_FLAGS], ["0"] * len(CLOSED_FLAGS))
                    self.assertFalse(list(Path(root).iterdir()))

    def test_exec_child_receives_private_file_but_not_raw(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "child.py"
            file.write_text(
                "import os, sys; from pathlib import Path; "
                "assert 'NICO_REQUESTER_SCOPED_POLICY_JSON' not in os.environ; "
                "assert Path(os.environ['NICO_REQUESTER_ISSUER_POLICY_FILE']).stat().st_mode & 511 == 384; "
                "assert sys.argv[1:] == ['--no-access-log']"
            )
            env = os.environ | self.configured | {
                RAW: json.dumps(self.document),
                "TMPDIR": root,
                "PYTHONPATH": str(Path.cwd()),
            }
            env.pop(POLICY, None)
            subprocess.run(
                [sys.executable, "scripts/requester_scoped_startup.py", sys.executable, str(file)],
                env=env, check=True, capture_output=True, timeout=10,
            )

    def test_inaccessible_root_fails_closed(self):
        args, env = prepare(self.argv, self.configured | {RAW: json.dumps(self.document)}, "/dev/null")
        self.assertEqual(args, [*self.argv, "--no-access-log"])
        self.assertNotIn(POLICY, env)
        self.assertEqual([env[name] for name in CLOSED_FLAGS], ["0"] * len(CLOSED_FLAGS))


class RequesterGenerationTests(unittest.TestCase):
    """Exercise the local gates without a provider, process launch or database."""

    def setUp(self):
        from contextvars import ContextVar
        from threading import Event
        from types import SimpleNamespace
        from uuid import uuid4
        from nico import requester_lifecycle as life, requester_activity as activity

        self.life, self.activity = life, activity
        runtime = {f"RAILWAY_{key}_ID": str(uuid4()) for key in life._IDS}
        runtime.update(NICO_LIFECYCLE_SCOPE_SHA256="1" * 64, NICO_LIFECYCLE_DATABASE_SHA256="2" * 64)
        self.enterContext(patch.dict(os.environ, runtime))
        self.enterContext(patch.multiple(life, _active=None, _gap=Event()))
        self.sink = self.enterContext(patch.object(life, "_record", return_value=True))
        self.view = dict(process_generation=uuid4().hex, application_revision="a" * 40,
                         entry_veto=False, requester_routes_registered=True, prefill_enabled=True,
                         observed_at="2026-01-01T00:00:00Z")
        self.observe = self.view.copy
        life.start(self.observe)
        self.origin = life.accepting()
        self.assertTrue(self.origin)
        self.attempt = SimpleNamespace(key=uuid4(), origin=self.origin, unresolved=False)
        self.enterContext(patch.object(activity, "_current", ContextVar("test", default=self.attempt)))

    def test_retention_and_loss(self):
        from hashlib import sha256
        request = ("raw-run", "sha256:" + "b" * 64, "a" * 40)
        self.activity.record_request_evidence(*request)
        self.assertEqual(self.sink.call_args.kwargs["intent_sha256"], "b" * 64)
        for locale in ("en", "es-MX"):
            body = b"private-report-" + locale.encode()
            self.activity.record_request_evidence(*request, locale=locale, content=body)
            self.assertEqual(self.sink.call_args.kwargs["edition_sha256"], sha256(body).hexdigest())
        self.assertNotIn("private-report", str(self.sink.call_args_list))
        self.assertNotIn("raw-run", str(self.sink.call_args_list))
        self.sink.return_value = False
        with self.assertRaises(PermissionError):
            self.activity.record_request_evidence(*request)
        self.assertTrue(self.attempt.unresolved)

    def test_shutdown_does_not_certify_exit(self):
        self.assertFalse(self.activity.attempt_fenced())
        self.life.stop(self.observe)
        self.assertIs(self.sink.call_args.kwargs["physical_exit_verified"], False)
        self.assertTrue(self.activity.attempt_fenced())
        self.life.renderer_event({"lifecycle_origin": self.origin}, "lease", "renderer_cleanup",
                                 group_exit_confirmed=False)
        self.assertIs(self.sink.call_args.kwargs["evidence_intact"], False)
        self.assertEqual(self.sink.call_args.args[0], self.origin)
        with self.assertRaises(RuntimeError):
            self.activity.require_current_attempt()

    def test_ambiguous_dispatch_and_generation_veto(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from nico.assessment_worker_jobs import JobConflict, WorkerJobs

        history = {"origin": self.origin.copy(), "transitions": []}
        job = dict(requester_attempt=str(self.attempt.key), requester_lifecycle=history,
                   identity={"release_revision": "a" * 40}, job_id="job", status="running",
                   attempts=1, worker_id="github:42:99:1",
                   dispatch=dict(state="unknown", nonce="a" * 32, repository_id="42",
                                 run_id=98, oidc_worker="github:42:99:1"))
        row = self.life.worker_transition(self.origin, job)
        self.assertEqual((row["submitted_run_id"], row["observed_run_id"]), (98, 99))
        self.assertNotIn("run_id", row)
        jobs = WorkerJobs.__new__(WorkerJobs)
        jobs.adapter = SimpleNamespace(_connect=lambda: nullcontext(object()))
        jobs._read = lambda *args, **kwargs: job
        jobs._now = lambda connection: 0
        jobs._require_original_attempt = lambda *args: None
        history["origin"]["scope_sha256"] = "3" * 64
        with self.assertRaises(JobConflict):
            jobs._change(None, lambda *args: self.fail("stale callback ran"))
        history["origin"] = self.origin.copy()

        def veto(*args):
            self.view["entry_veto"] = True
            return None, False

        with self.assertRaises(JobConflict):
            jobs._change(None, veto)
        self.assertIsNone(self.life.accepting())

    def test_drain_rejects_changed_identity_or_incomplete_snapshot(self):
        from datetime import datetime, timedelta, timezone
        from nico.requester_drain import _COUNTS

        now = datetime.now(timezone.utc)
        boot = now - timedelta(days=1)
        ids = ("db", "schema", "runtime", "runtime")
        identity = dict(zip(("database", "schema", "login", "runtime"), map(self.life.fingerprint, ids)))
        identity.update(scope_sha256=self.origin["scope_sha256"], postgres_started_at=boot.isoformat())
        self.life.stop(self.observe)
        self.view.update(entry_veto=True, prefill_enabled=False, requester_routes_registered=False)
        os.environ["NICO_LIFECYCLE_DATABASE_SHA256"] = self.life.fingerprint(
            json.dumps(identity, sort_keys=True, separators=(",", ":")))
        self.life.start(self.observe)
        origin = self.life.current()
        counts = dict.fromkeys(_COUNTS, 0)
        self.assertEqual(len(counts), 16)

        def bind(data=counts, at=now, names=ids, started=boot):
            return self.life.drain_binding(origin, at, data, 12, *names, started)

        self.assertEqual(bind()["provider_binding"], "unverified")
        self.assertIsNone(bind(started=boot + timedelta(seconds=1)))
        self.assertIsNone(bind(names=(*ids[:3], "operator")))
        self.assertIsNone(bind(at=now - timedelta(minutes=1)))
        self.assertIsNone(bind(data={**counts, "running_runs": False}))
        counts.pop("outstanding_attempts")
        self.assertIsNone(bind())


if __name__ == "__main__":
    unittest.main()
