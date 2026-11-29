from contextlib import closing
import os
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA as STATE_SCHEMA
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA
from nico.self_serve_candidate.runtime_mount import install_requester_prefill

ORIGIN = "https://nico.example"
PREFIX = "/requester/self-serve"
CONFIG = {
    "NICO_REQUESTER_PREFILL_ENABLED": "1",
    "NICO_REQUESTER_PREFILL_RETENTION_VERIFIED": "1",
    "NICO_REQUESTER_ORIGIN": ORIGIN,
    "NICO_REQUESTER_GITHUB_CALLBACK": ORIGIN + PREFIX + "/callback",
    "NICO_REQUESTER_GITHUB_CLIENT_ID": "fixture_id",
    "NICO_REQUESTER_GITHUB_CLIENT_SECRET": "fixture",
    "NICO_REQUESTER_TERMS_REVISION": "ordinary-v1",
}


class RuntimeMount(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = temporary.name + "/schema.db"
        self.calls = 0

        def connect():
            self.calls += 1
            return sqlite3.connect(self.path)

        store = SimpleNamespace(_dialect="postgres", _connection_factory=connect)
        self.app.state.comprehensive_api_controller = SimpleNamespace(
            _service=SimpleNamespace(_store=store),
        )
        self.app.state.comprehensive_runtime = {
            "persistence_adapter": "postgres",
            "survives_container_replacement_verified": True,
        }

    def routes(self):
        return {path for suffix in ("/sign-in", "/callback", "/prefill")
                if (path := PREFIX + suffix) and TestClient(self.app, base_url=ORIGIN).request(
                    "POST" if suffix == "/sign-in" else "GET", path).status_code != 404}

    def install(self, env):
        with patch.dict(os.environ, env, clear=True):
            return install_requester_prefill(self.app)

    def test_disabled_or_unreviewed_retention_never_connects(self):
        self.assertFalse(self.install({}))
        self.assertFalse(self.install({**CONFIG, "NICO_REQUESTER_PREFILL_RETENTION_VERIFIED": ""}))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())

    def test_mismatched_callback_or_non_durable_store_never_connects(self):
        self.assertFalse(self.install({**CONFIG, "NICO_REQUESTER_GITHUB_CALLBACK": "https://other.example/return"}))
        self.app.state.comprehensive_runtime["survives_container_replacement_verified"] = False
        self.assertFalse(self.install(CONFIG))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())

    def test_missing_tables_does_not_create_schema_or_mount(self):
        self.assertFalse(self.install(CONFIG))
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [])
        self.assertEqual(self.routes(), set())

    def test_commissioned_route_shape_is_idempotent_and_not_an_assessment(self):
        with closing(sqlite3.connect(self.path)) as con:
            con.execute(STATE_SCHEMA)
            con.execute(PREFILL_SCHEMA)
        self.assertTrue(self.install(CONFIG))
        routes_after_first_install = tuple(self.app.routes)
        self.assertTrue(self.install(CONFIG))
        self.assertEqual(tuple(self.app.routes), routes_after_first_install)
        self.assertEqual(self.calls, 1)
        paths = {PREFIX + suffix for suffix in ("/sign-in", "/callback", "/prefill")}
        self.assertEqual(self.routes(), paths)
        self.assertEqual(TestClient(self.app, base_url=ORIGIN).get(PREFIX + "/prefill").status_code, 204)


if __name__ == "__main__":
    unittest.main()
