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


if __name__ == "__main__":
    unittest.main()
