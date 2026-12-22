from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nico.requester_activity import ACTIVITY_TABLE_OK
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA as STATE_SCHEMA
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA
from nico.self_serve_candidate.runtime_mount import install_requester_prefill

ORIGIN = "https://nico.front.test"
BACKEND = "https://nico.back.test"
BASE = "/requester/self-serve"
PREFIX = BASE + "/direct-v1"
ACTIVITY_SCHEMA = "CREATE TABLE nico_requester_activity (attempt TEXT NOT NULL PRIMARY KEY)"
HEADERS = {"X-Nico-Requester-Protocol": "direct-return-v1", "Origin": ORIGIN}
CONFIG = {
    "NICO_REQUESTER_ENTRY_ENABLED": "1",
    "NICO_REQUESTER_PREFILL_ENABLED": "1",
    "NICO_REQUESTER_PREFILL_RETENTION_VERIFIED": "1",
    "NICO_REQUESTER_ORIGIN": ORIGIN,
    "NICO_REQUESTER_DIRECT_RETURN_ENABLED": "1",
    "NICO_REQUESTER_BACKEND_ORIGIN": BACKEND,
    "NICO_REQUESTER_GITHUB_CALLBACK": BACKEND + BASE + "/railway-callback",
    "NICO_REQUESTER_GITHUB_CLIENT_ID": "fixture_id",
    "NICO_REQUESTER_GITHUB_CLIENT_SECRET": "fixture",
    "NICO_REQUESTER_TERMS_REVISION": "ordinary-v1",
}


class RuntimeMount(unittest.TestCase):
    def setUp(self):
        # Keep the serving flag explicit after the scoped startup fixture exits.
        self.enterContext(patch.dict(os.environ, {"NICO_REQUESTER_ENTRY_ENABLED": "1"}))
        self.app = FastAPI()
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = temporary.name + "/schema.db"
        self.calls = 0

        class Cursor(sqlite3.Cursor):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

            def execute(self, statement, parameters=()):
                if statement == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY":
                    statement = "BEGIN"
                elif statement == "SET LOCAL synchronous_commit = on":
                    statement = "BEGIN"
                elif ACTIVITY_TABLE_OK in statement:
                    # Model a commissioned PostgreSQL catalog in this SQLite
                    # fixture only. Keep real UUID writes, commits and row counts.
                    (attempt,) = parameters
                    assert isinstance(attempt, UUID)
                    parameters = (str(attempt),)
                    statement = statement.replace(ACTIVITY_TABLE_OK, "1")
                return super().execute(statement.replace("%s", "?"), parameters)

        class Connection(sqlite3.Connection):
            autocommit = False

            def cursor(self):
                return super().cursor(factory=Cursor)

        def connect():
            self.calls += 1
            conn = sqlite3.connect(self.path, factory=Connection)
            conn.create_function("has_table_privilege", 2, lambda table, privilege:
                                 (table, privilege) == ("nico_requester_activity", "DELETE"))
            conn.create_function("has_column_privilege", 3, lambda table, column, privilege:
                                 (table, column, privilege) == ("nico_requester_activity", "attempt", "SELECT"))
            return conn

        store = SimpleNamespace(_dialect="postgres", _connection_factory=connect)
        self.app.state.comprehensive_api_controller = SimpleNamespace(
            _service=SimpleNamespace(_store=store),
        )
        self.app.state.comprehensive_runtime = {
            "persistence_adapter": "postgres",
            "survives_container_replacement_verified": True,
        }

    def routes(self):
        return {path for suffix in ("/sign-in", "/complete", "/prefill")
                if (path := PREFIX + suffix) and TestClient(self.app, base_url=BACKEND, headers=HEADERS).request(
                    "GET" if suffix == "/prefill" else "POST", path).status_code != 404}

    def install(self, env):
        with patch.dict(os.environ, env, clear=True):
            return install_requester_prefill(self.app)

    def test_disabled_or_unreviewed_retention_never_connects(self):
        self.assertFalse(self.install({}))
        self.assertFalse(self.install({**CONFIG, "NICO_REQUESTER_PREFILL_RETENTION_VERIFIED": ""}))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())

    def test_closed_entry_prevents_mount_even_with_prefill_configured(self):
        config = dict(CONFIG)
        del config["NICO_REQUESTER_ENTRY_ENABLED"]
        self.assertFalse(self.install(config))
        for invalid in ("", "0", "true", "01"):
            self.assertFalse(self.install({**CONFIG, "NICO_REQUESTER_ENTRY_ENABLED": invalid}))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())

    def test_closed_entry_denies_already_mounted_requester_routes(self):
        self._commission_reports(prepared=True)
        client = TestClient(self.app, base_url=BACKEND, headers=HEADERS)
        calls = self.calls
        with patch.dict(os.environ, {"NICO_REQUESTER_ENTRY_ENABLED": "0"}):
            for step in ("sign-in", "complete", "prefill", "recover", "accept", "progress", "download"):
                response = client.request("GET" if step == "prefill" else "POST", PREFIX + "/" + step)
                self.assertEqual(response.status_code, 404, step)
                self.assertIn("no-store", response.headers["cache-control"])
            self.assertEqual(client.post(BASE + "/railway-start").status_code, 404)
        self.assertEqual(self.calls, calls)

    def test_regular_api_cannot_mount_requester_with_pilot_configuration(self):
        for mode in ("1", "", "true", "01"):
            with self.subTest(mode=mode):
                self.assertFalse(self.install({**CONFIG, "NICO_REQUESTER_PILOT_ONLY": mode}))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())

    def test_private_pilot_refuses_regular_controller_and_missing_configuration(self):
        for mode in ("0", "1"):
            with self.subTest(mode=mode), patch.dict(os.environ, {
                **CONFIG, "NICO_REQUESTER_PILOT_ONLY": mode, "NICO_REQUESTER_HANDOFF_ENABLED": "1",
            }, clear=True):
                self.assertFalse(install_requester_prefill(self.app, pilot=True))
        from nico.comprehensive_api_controller import ComprehensiveApiController
        from nico.self_serve_candidate.issuer_policy import IssuerPolicy
        scope = IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=12, app_id=56,
                             installation_id=34, repository_id=78, commit_sha="a" * 40)
        policy_file = Path(self.path).with_suffix(".json")
        policy_file.write_text(scope.model_dump_json())
        self.app.state.comprehensive_api_controller = ComprehensiveApiController(
            self.app.state.comprehensive_api_controller._service)
        with patch.dict(os.environ, {
            **CONFIG, "NICO_REQUESTER_PILOT_ONLY": "1", "NICO_REQUESTER_HANDOFF_ENABLED": "1",
            "NICO_REQUESTER_GITHUB_APP_ID": "56", "NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED": "1",
            "NICO_REQUESTER_ISSUER_POLICY_FILE": str(policy_file),
        }, clear=True):
            self.assertFalse(install_requester_prefill(self.app, pilot=True))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())

    def test_mismatched_callback_or_non_durable_store_never_connects(self):
        for override in ({"NICO_REQUESTER_GITHUB_CALLBACK": ORIGIN + BASE + "/callback"},
                         {"NICO_REQUESTER_DIRECT_RETURN_ENABLED": "0"},
                         {"NICO_REQUESTER_BACKEND_ORIGIN": ORIGIN},
                         {"NICO_REQUESTER_BACKEND_ORIGIN": "https://other.example",
                          "NICO_REQUESTER_GITHUB_CALLBACK": "https://other.example" + BASE + "/railway-callback"},
                         {"NICO_REQUESTER_GITHUB_CALLBACK": "https://other.example/return"}):
            self.assertFalse(self.install({**CONFIG, **override}))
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
            con.execute(ACTIVITY_SCHEMA)
            con.execute(STATE_SCHEMA)
            con.execute(PREFILL_SCHEMA)
        self.assertTrue(self.install(CONFIG))
        routes_after_first_install = tuple(self.app.routes)
        self.assertTrue(self.install(CONFIG))
        self.assertEqual(tuple(self.app.routes), routes_after_first_install)
        self.assertEqual(self.calls, 1)
        paths = {PREFIX + suffix for suffix in ("/sign-in", "/complete", "/prefill")}
        self.assertEqual(self.routes(), paths)
        self.assertEqual(TestClient(self.app, base_url=BACKEND, headers=HEADERS).get(PREFIX + "/prefill").status_code, 204)
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM nico_requester_activity").fetchone(), (0,))

    def _commission_reports(self, *, prepared, extra_config=None):
        from nico.comprehensive_run_store import ComprehensiveRunStore
        from nico.self_serve_candidate.bilingual_seal import SQLITE_SCHEMA as EDITIONS_SCHEMA
        from nico.self_serve_candidate.report_store import GRANT_SCHEMA
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(ACTIVITY_SCHEMA)
            connection.execute(STATE_SCHEMA)
            connection.execute(PREFILL_SCHEMA)
            if prepared:
                connection.execute(GRANT_SCHEMA)
                connection.execute(EDITIONS_SCHEMA)
        ComprehensiveRunStore(lambda: sqlite3.connect(self.path), dialect="sqlite").ensure_schema()
        self.assertTrue(self.install({**CONFIG, "NICO_REQUESTER_HANDOFF_ENABLED": "1",
                                      "NICO_REQUESTER_GITHUB_APP_ID": "56", **(extra_config or {})}))
        self.assertTrue(self.app.state.requester_handoff_enabled)
        self.assertTrue(self.app.state.requester_progress_enabled)
        self.assertEqual(self.app.state.requester_reports_enabled, prepared)

    def test_ordinary_pinned_mode_requires_an_exact_policy_before_mounting(self):
        from nico.self_serve_candidate.issuer_policy import IssuerPolicy

        policy_file = Path(self.path).with_suffix(".json")
        mode = {"NICO_REQUESTER_REQUIRE_PINNED_ADMISSION": "1", "NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED": "1",
                "NICO_REQUESTER_ISSUER_POLICY_FILE": str(policy_file)}
        config = {**CONFIG, **mode, "NICO_REQUESTER_HANDOFF_ENABLED": "1", "NICO_REQUESTER_GITHUB_APP_ID": "56"}
        scope = IssuerPolicy(policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=12, app_id=56,
                             installation_id=34, repository_id=78, commit_sha="a" * 40)
        self.assertFalse(self.install(config))
        policy_file.write_text("invalid")
        self.assertFalse(self.install(config))
        standing = scope.model_copy(update={"policy": "ordinary-zero-review-en-es-MX-v2", "commit_sha": None,
                                            "commit_source": "accepted_request"})
        policy_file.write_text(standing.model_dump_json())
        self.assertFalse(self.install(config))
        policy_file.write_text(scope.model_dump_json())
        for invalid in ({"NICO_REQUESTER_GITHUB_APP_ID": "57"}, {"NICO_REQUESTER_HANDOFF_ENABLED": "0"},
                        {"NICO_REQUESTER_REQUIRE_PINNED_ADMISSION": "yes"}):
            with self.subTest(invalid=invalid):
                self.assertFalse(self.install({**config, **invalid}))
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.routes(), set())
        self._commission_reports(prepared=True, extra_config=mode)
        self.assertEqual(self.app.state.requester_pinned_scope, scope)
        self.assertIsNone(self.app.state.requester_pilot_scope)

    def test_missing_report_tables_preserve_intake_and_fail_private_reads_closed(self):
        self._commission_reports(prepared=False)
        client = TestClient(self.app, base_url=BACKEND, headers=HEADERS)
        run_id = "comprun_5251" + "e" * 28
        progress = client.post(PREFIX + "/progress", json={"run_id": run_id}, headers={"origin": ORIGIN})
        self.assertEqual(progress.status_code, 401)
        self.assertIn("no-store", progress.headers["cache-control"])
        self.assertEqual(client.post("/internal/requester-reports/" + run_id + "/activate").status_code, 404)
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertIsNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE name='nico_self_serve_report_grants'").fetchone())

    def test_prepared_report_tables_mount_private_and_internal_paths(self):
        self._commission_reports(prepared=True)
        client = TestClient(self.app, base_url=BACKEND, headers=HEADERS)
        run_id = "comprun_5251" + "e" * 28
        for suffix, extra in (("progress", {}), ("download", {"locale": "en"})):
            response = client.post(PREFIX + "/" + suffix, json={"run_id": run_id, **extra},
                                   headers={"origin": ORIGIN})
            self.assertEqual(response.status_code, 401)
        self.assertEqual(client.post("/internal/requester-reports/" + run_id + "/activate").status_code, 404)
        self.assertEqual(client.post(PREFIX + "/internal/requester-reports/" + run_id + "/activate").status_code, 404)

    def test_expiry_worker_sweeps_both_tables_then_preserves_live_rows(self):
        from nico.self_serve_candidate.runtime_mount import _Retention
        oauth, prefill = "nico_self_serve_oauth_pending", "nico_self_serve_requester_prefill"
        def insert(marker, deadline):
            with closing(sqlite3.connect(self.path)) as con:
                con.execute("INSERT INTO nico_self_serve_oauth_pending VALUES (?, ?, ?, ?, ?, ?)",
                            (marker, b"binding", ORIGIN + PREFIX + "/callback", deadline, "fixture", "fixture"))
                con.execute("INSERT INTO nico_self_serve_requester_prefill VALUES (?, ?, ?, ?)",
                            (marker, 42, deadline, "fixture"))
                con.commit()

        def sizes():
            with closing(sqlite3.connect(self.path)) as con:
                return tuple(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in (oauth, prefill))

        with closing(sqlite3.connect(self.path)) as con:
            con.execute(ACTIVITY_SCHEMA)
            con.execute(STATE_SCHEMA)
            con.execute(PREFILL_SCHEMA)
        insert(b"expired-before-boot", time() - 1)
        insert(b"current", time() + 100)
        self.assertTrue(self.install(CONFIG))
        form = {"repository": "Example/Fixture", "full_name": "Fixture Author",
                "permission_attested": True, "terms_shown": "ordinary-v1", "locale": "es-MX"}
        headers = {"Origin": ORIGIN}
        client = TestClient(self.app, base_url=BACKEND, headers=HEADERS)
        self.assertEqual(client.post(PREFIX + "/sign-in", json=form, headers=headers).status_code, 503)
        with patch.object(_Retention, "interval", 0.02), client:
            self.assertEqual(sizes(), (1, 1))
            insert(b"expired-during-uptime", time() - 1)
            end = monotonic() + 2
            while sizes() != (1, 1) and monotonic() < end:
                sleep(0.02)
            self.assertEqual(sizes(), (1, 1))
            self.assertEqual(client.post(PREFIX + "/sign-in", json=form, headers=headers).status_code, 200)
        self.assertEqual(client.post(PREFIX + "/sign-in", json=form, headers=headers).status_code, 503)


if __name__ == "__main__":
    unittest.main()
