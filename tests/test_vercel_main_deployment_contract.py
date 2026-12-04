"""Keep the resumed main release path compatible with exact-SHA proofs."""
from __future__ import annotations

from fnmatch import fnmatchcase
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class VercelMainDeploymentContractTests(unittest.TestCase):
    def assert_main_deployment_enabled(self, relative_path: str) -> None:
        config = json.loads((ROOT / relative_path).read_text(encoding="utf-8"))
        deployment_enabled = config.get("git", {}).get("deploymentEnabled")
        self.assertIsInstance(deployment_enabled, dict, relative_path)
        self.assertIs(
            deployment_enabled.get("main"),
            True,
            f"{relative_path}: main must deploy before exact-SHA production proofs can run",
        )
        self.assertIsNot(
            config.get("github", {}).get("enabled"),
            False,
            f"{relative_path}: legacy GitHub disable must not block the release path",
        )

    def test_native_qualification_excludes_only_its_own_preview(self) -> None:
        qualification_branch = "qualification/owned-requester-evidence"
        for relative_path in ("vercel.json", "apps/web/vercel.json"):
            with self.subTest(config=relative_path):
                config = json.loads((ROOT / relative_path).read_text(encoding="utf-8"))
                rules = config["git"]["deploymentEnabled"]
                self.assertIs(rules.get(qualification_branch), False)
                self.assertFalse(any(enabled for pattern, enabled in rules.items()
                                     if fnmatchcase(qualification_branch, pattern)))
                other_branch = "qualification/unrelated-preview"
                matching = [enabled for pattern, enabled in rules.items() if fnmatchcase(other_branch, pattern)]
                self.assertTrue(any(matching) if matching else True)

    def test_ordinary_release_branch_suppresses_preview(self) -> None:
        for name in ("vercel.json", "apps/web/vercel.json"):
            with self.subTest(name=name):
                config = json.loads((ROOT / name).read_text(encoding="utf-8"))
                self.assertIs(config["git"]["deploymentEnabled"].get("fix/ordinary-direct-return-privacy"), False)

    def test_repository_root_allows_main_deployment(self) -> None:
        self.assert_main_deployment_enabled("vercel.json")

    def test_web_project_allows_main_deployment(self) -> None:
        self.assert_main_deployment_enabled("apps/web/vercel.json")


if __name__ == "__main__":
    unittest.main()
