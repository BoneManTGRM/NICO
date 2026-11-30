import os
from pathlib import Path
import subprocess
import unittest

import yaml


class CodeQLPublicationBoundary(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/codeql.yml"
        self.workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.job = self.workflow["jobs"]["analyze"]

    def test_scans_are_ingested_without_publishing_the_source_database(self):
        events = self.workflow[True]
        self.assertEqual(events["pull_request"]["branches"], ["main"])
        self.assertEqual(events["push"]["branches"], ["main"])
        self.assertTrue(events["schedule"])
        self.assertNotIn("if", self.job)
        self.assertEqual(self.job["permissions"]["security-events"], "write")
        languages = self.job["strategy"]["matrix"]["include"]
        self.assertEqual({entry["language"] for entry in languages}, {"javascript-typescript", "python"})
        steps = self.job["steps"]
        analyze, = (s for s in steps if s.get("uses", "").startswith("github/codeql-action/analyze@"))
        self.assertNotIn("if", analyze)
        self.assertEqual(analyze["with"].get("upload-database"), "false")
        self.assertEqual(analyze["with"]["upload"], "always")
        self.assertEqual(analyze["with"]["category"], "/language:${{matrix.language}}")
        self.assertFalse(any(s.get("uses", "").startswith("actions/upload-artifact@") for s in steps))

    def test_debug_fails_the_check_before_checkout_or_codeql_post_hooks(self):
        guard = self.job["steps"][0]
        self.assertNotIn("if", guard)
        self.assertNotIn("continue-on-error", guard)
        self.assertIn("run", guard)
        for debug, should_succeed in [(None, True), ("0", True), ("1", False)]:
            with self.subTest(debug=debug):
                env = os.environ.copy()
                env.pop("RUNNER_DEBUG", None)
                if debug is not None:
                    env["RUNNER_DEBUG"] = debug
                result = subprocess.run(["bash", "-eu", "-c", guard["run"]], env=env, capture_output=True)
                self.assertEqual(result.returncode == 0, should_succeed)
