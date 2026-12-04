"""Exercise the ordinary requester routes without contacting a provider or starting a worker."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier, Event, current_thread
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

from nico import comprehensive_api_routes as ordinary
from nico.comprehensive_api_controller import ComprehensiveApiController
from nico.comprehensive_run_service import ComprehensiveRunService
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.self_serve_candidate.download_binding import (
    DownloadSnapshot, DownloadUnavailable, Edition, Grant, Principal,
)
from nico.self_serve_candidate.github_oauth_exchange import exchange_github_actor
from nico.self_serve_candidate.github_target import resolve_target
from nico.self_serve_candidate.issuer_policy import IssuerPolicy
from nico.self_serve_candidate.oauth_state import GithubAppFlow
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA as STATE_SCHEMA, SqlOAuthStateStore
from nico.self_serve_candidate.ordinary_intake import accept_ordinary_request
from nico.self_serve_candidate.report_store import RequesterReportStore
from nico.self_serve_candidate.requester_handoff import OrdinaryRequesterHandoff
from nico.self_serve_candidate.requester_reports import RequesterReports
from nico.self_serve_candidate.prefill_browser_receipt import PrefillBrowserReceipts
from nico.self_serve_candidate.prefill_http import PrefillDependencies
from nico.self_serve_candidate.prefill_session import compose_requester_prefill
from nico.self_serve_candidate.prefill_store import PREFILL_TTL_SECONDS, SQLITE_SCHEMA as PREFILL_SCHEMA, SqlRequesterPrefill
from nico.self_serve_candidate.provider_download import RepositoryScope, VerifiedSession, download_for_requester
from nico.self_serve_candidate.sealed_readback import SealedPdf

ORIGIN = "https://nico.example"
PREFIX = "/requester/self-serve"
CALLBACK = ORIGIN + PREFIX + "/callback"
FORM = {
    "repository": "Example/Project",
    "full_name": "María Núñez",
    "permission_attested": True,
    "terms_shown": "ordinary-v1",
    "locale": "es-MX",
}
APP, INSTALLATION, REPOSITORY = 56, 34, 78
OWNER, COLLEAGUE = 12, 19
COMMIT = "bc" * 20


class SyntheticGitHub:
    """Two valid repository admins can sign in independently. Only one owns the run."""

    def __init__(self, *, callback=CALLBACK, owner=OWNER, app=APP, installation=INSTALLATION,
                 repository_id=REPOSITORY, repository=FORM["repository"], commit=COMMIT, require_pkce_code=False):
        self.callback = callback
        self.require_pkce_code = require_pkce_code
        self.owner = owner
        self.app = app
        self.repository = repository
        self.tokens = {actor: "ghu_" + str(actor).zfill(2) * 15 for actor in (owner, COLLEAGUE)}
        self.revoked = set()
        self.admin = True
        self.visibility = "PUBLIC"
        self.repo_id = repository_id
        self.commit = commit
        self.commit_objects = {commit: {"__typename": "Commit", "oid": commit}}
        self.installation = installation
        self.exchanges = 0

    def __call__(self, request):
        path = request.url.path
        if request.method == "POST" and path == "/login/oauth/access_token":
            assert request.url.host == "github.com"
            params = parse_qs(request.content.decode())
            assert params["redirect_uri"] == [self.callback]
            assert len(params["code_verifier"][0]) == 43
            code, = params["code"]
            if self.require_pkce_code:
                from base64 import urlsafe_b64encode
                from hashlib import sha256

                code, challenge = code.split(".", 1)
                verifier, = params["code_verifier"]
                assert urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode() == challenge
            actor = {"owner": self.owner, "colleague": COLLEAGUE}[code]
            self.exchanges += 1
            return httpx.Response(200, json={
                "access_token": self.tokens[actor], "token_type": "bearer", "scope": "", "expires_in": 28800,
            })
        assert request.url.host == "api.github.com"
        actor = next((actor for actor, token in self.tokens.items()
                      if request.headers.get("authorization") == "Bearer " + token), None)
        if actor is None or actor in self.revoked:
            return httpx.Response(401)
        if request.method == "POST" and path == "/graphql":
            query = json.loads(request.content)
            variables = dict(query["variables"])
            oid = variables.pop("oid", None)
            owner, name = self.repository.split("/")
            assert variables == {"owner": owner, "name": name}
            if oid is None:
                assert "defaultBranchRef" in query["query"]
                target = {"__typename": "Commit", "oid": self.commit}
                self.commit_objects[self.commit] = target
                fields = {"defaultBranchRef": {"target": target}}
            else:
                assert "object(oid: $oid)" in query["query"] and "defaultBranchRef" not in query["query"]
                fields = {"object": self.commit_objects.get(oid)}
            return httpx.Response(200, json={"data": {"repository": {
                "databaseId": self.repo_id, "visibility": self.visibility, "nameWithOwner": self.repository,
                "owner": {"databaseId": 90}, **fields,
            }}})
        assert request.method == "GET"
        repo = {
            "id": self.repo_id, "full_name": self.repository, "default_branch": "main",
            "owner": {"id": 90, "type": "Organization"},
            "permissions": {"admin": self.admin, "push": True, "pull": True},
        }
        if path == "/user":
            return httpx.Response(200, json={"id": actor, "type": "User"})
        if path == "/user/installations":
            installation = {"id": self.installation, "app_id": self.app, "suspended_at": None, "account": {"id": 90}}
            return httpx.Response(200, json={"total_count": 1, "installations": [installation]})
        if path == f"/user/installations/{self.installation}/repositories":
            return httpx.Response(200, json={"total_count": 1, "repositories": [repo]})
        raise AssertionError(f"Unexpected synthetic provider path {path}")


def sample_pdf(text):
    out = BytesIO()
    page = Canvas(out, invariant=True)
    page.drawString(36, 720, text)
    page.save()
    return out.getvalue()


class RequesterHandoffTest(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.terms = FORM["terms_shown"]
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ordinary.db"
        connect = lambda: sqlite3.connect(self.path, timeout=10)
        with connect() as conn:
            conn.execute(STATE_SCHEMA)
            conn.execute(PREFILL_SCHEMA)
        store = ComprehensiveRunStore(connect, dialect="sqlite")
        store.ensure_schema()
        # No stage executors are installed in this proof.
        self.service = ComprehensiveRunService(store, {})
        self.app = FastAPI()
        ordinary.register_comprehensive_api_routes(self.app, controller=ComprehensiveApiController(self.service))
        self.github = SyntheticGitHub()
        self.provider = httpx.Client(transport=httpx.MockTransport(self.github))
        self.addCleanup(self.provider.close)
        self.starts = []
        controller = self.app.state.comprehensive_api_controller
        create = controller.start

        def inert_start(payload):
            self.starts.append(payload["run_id"])
            self.assertEqual(payload["commit_sha"], COMMIT)
            return create(payload)

        controller.start = inert_start
        capture = patch("nico.comprehensive_api_routes.capture_repository_snapshot",
                        side_effect=AssertionError("pinned run must defer provider acquisition"))
        capture.start()
        self.addCleanup(capture.stop)
        self.jobs = []
        self.job_started = Event()
        release_job = Event()
        workers = []

        def inert_job(run_id, payload, *, browser_projection):
            workers.append(current_thread())
            self.jobs.append(run_id)
            self.job_started.set()
            release_job.wait(10)

        controller.continue_run = inert_job

        def finish_job():
            release_job.set()
            for worker in workers:
                worker.join(timeout=10)

        self.addCleanup(finish_job)
        clock = lambda: self.now
        flow = GithubAppFlow(SqlOAuthStateStore(connect, dialect="sqlite"), configured_redirect=CALLBACK, clock=clock)
        prefill = SqlRequesterPrefill(connect, dialect="sqlite", clock=clock)

        def exchange(code, pending):
            return exchange_github_actor(self.provider, client_id="fixture_id", client_secret="fixture",
                                         code=code, pending=pending, configured_redirect=CALLBACK)

        deps = PrefillDependencies(ORIGIN, "fixture_id", flow, lambda: self.terms, exchange, self.fail)

        def install(app, *, pilot_scope=None):
            reports = None
            pinned_scope = getattr(app.state, "requester_pinned_scope", None)
            if pinned_scope is not None:
                reports = RequesterReports(
                    RequesterReportStore(connect, dialect="sqlite", pilot=pilot_scope is not None),
                    client_factory=lambda: httpx.Client(transport=httpx.MockTransport(self.github)),
                    delivery_ready=False, pinned_scope=pinned_scope,
                )
            handoff = OrdinaryRequesterHandoff(
                resolve_target=lambda session, intake, *, pinned_commit=None: resolve_target(
                    self.provider, session, app_id=APP, repository=intake.repository, pinned_commit=pinned_commit),
                accept=accept_ordinary_request, store=prefill, clock=clock, key=b"independent synthetic requester proof",
                pilot_scope=pilot_scope, pinned_scope=pinned_scope, reports=reports,
            )
            app.include_router(compose_requester_prefill(
                deps, sessions=PrefillBrowserReceipts(prefill), store=prefill, handoff=handoff))
            if reports:
                app.include_router(reports.router(handoff, browser_origin=ORIGIN))

        self.install = install
        self.install(self.app)
        self.owner = self.browser()

    def browser(self, app=None):
        client = TestClient(app or self.app, base_url=ORIGIN, follow_redirects=False)
        self.addCleanup(client.close)
        return client

    def start(self, browser):
        result = browser.post(PREFIX + "/sign-in", headers={"Origin": ORIGIN}, json=FORM)
        self.assertEqual(result.status_code, 200, result.text)
        return parse_qs(urlsplit(result.json()["authorization_url"]).query)["state"][0]

    def sign_in(self, browser, code="owner"):
        params = {"state": self.start(browser), "code": code}
        callback = browser.get(PREFIX + "/callback", params=params)
        self.assertEqual(callback.status_code, 303, callback.text)
        self.assertEqual(callback.headers["location"], "/es/requester/assessment")
        self.assertNotIn(self.github.tokens[OWNER], str(callback.headers))
        restored = browser.get(PREFIX + "/prefill")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertIn("no-store", restored.headers["cache-control"])
        form = restored.json()
        self.assertEqual({k: form[k] for k in FORM}, FORM)
        return form["handoff_id"], params

    def accept(self, browser, handoff, **extra):
        return browser.post(PREFIX + "/accept", headers={"Origin": ORIGIN}, json={
            "handoff_id": handoff, "terms_shown": FORM["terms_shown"], "locale": FORM["locale"], **extra,
        })

    def pinned_browser(self, *, pilot=True):
        scope = IssuerPolicy(
            policy="ordinary-zero-review-en-es-MX-v1", recipient_actor_id=OWNER, app_id=APP,
            installation_id=INSTALLATION, repository_id=REPOSITORY, commit_sha=COMMIT,
        )
        policy_file = self.path.with_name("policy.json")
        policy_file.write_text(scope.model_dump_json())
        env = patch.dict(os.environ, {"NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED": "1",
                                      "NICO_REQUESTER_ISSUER_POLICY_FILE": str(policy_file)})
        env.start()
        self.addCleanup(env.stop)
        app = FastAPI()
        app.state.comprehensive_api_controller = self.app.state.comprehensive_api_controller
        app.state.requester_pinned_scope = scope
        app.state.requester_pilot_scope = scope if pilot else None
        self.install(app, pilot_scope=app.state.requester_pilot_scope)
        return self.browser(app), scope, policy_file

    def recover(self, browser, run_id, action, *, locale="en", code="owner"):
        started = browser.post(PREFIX + "/recover", headers={"Origin": ORIGIN}, json={
            "run_id": run_id, "action": action, "locale": locale})
        self.assertEqual(started.status_code, 200, started.text)
        state = parse_qs(urlsplit(started.json()["authorization_url"]).query)["state"][0]
        return browser.get(PREFIX + "/callback", params={"state": state, "code": code})

    def test_pilot_only_allows_pinned_request_and_checks_again_before_accept(self):
        browser, scope, policy_file = self.pinned_browser()

        def callback(code):
            return browser.get(PREFIX + "/callback", params={"code": code, "state": self.start(browser)})

        self.assertEqual(callback("colleague").status_code, 403)
        for field, other in (("repo_id", REPOSITORY + 1), ("installation", INSTALLATION + 1),
                             ("commit", "cd" * 20)):
            with self.subTest(field=field), patch.object(self.github, field, other):
                self.assertEqual(callback("owner").status_code, 403)

        handoff, _ = self.sign_in(browser)
        # A valid replacement delegation still cannot widen this running pilot.
        policy_file.write_text(scope.model_copy(update={"recipient_actor_id": COLLEAGUE}).model_dump_json())
        self.assertEqual(browser.get(PREFIX + "/prefill").status_code, 204)
        self.assertEqual(self.accept(browser, handoff).status_code, 403)
        self.assertEqual(callback("colleague").status_code, 403)
        self.assertEqual((self.starts, self.jobs), ([], []))

    def test_pinned_ordinary_admission_requires_exact_request_before_reservation(self):
        browser, policy, policy_file = self.pinned_browser(pilot=False)

        def callback(code="owner"):
            return browser.get(PREFIX + "/callback", params={"code": code, "state": self.start(browser)})

        self.assertEqual(callback("colleague").status_code, 403)
        for field, value in (("repo_id", REPOSITORY + 1), ("installation", INSTALLATION + 1),
                             ("commit", "cd" * 20)):
            with self.subTest(field=field), patch.object(self.github, field, value):
                self.assertEqual(callback().status_code, 403)
        handoff, _ = self.sign_in(browser)
        for field, value in (("app_id", APP + 1), ("commit_sha", "cd" * 20)):
            policy_file.write_text(policy.model_copy(update={field: value}).model_dump_json())
            self.assertEqual(self.accept(browser, handoff).status_code, 403)
        policy_file.unlink()
        self.assertEqual(self.accept(browser, handoff).status_code, 403)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nico_comprehensive_intake_reservations").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nico_comprehensive_runs").fetchone()[0], 0)
        self.assertEqual((self.starts, self.jobs), ([], []))

        policy_file.write_text(policy.model_dump_json())
        accepted = self.accept(browser, handoff)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        run_id = accepted.json()["run_id"]
        self.assertEqual(self.accept(browser, handoff).json(), {"run_id": run_id})
        self.assertEqual(browser.get(PREFIX + "/prefill").json()["run_id"], run_id)
        self.assertTrue(self.job_started.wait(5))
        self.assertEqual((self.starts, self.jobs), ([run_id], [run_id]))
        binding = self.service.load_public_intake(run_id)["payload"]["requester_binding"]
        self.assertNotIn("pilot", binding)
        self.assertEqual(self.recover(browser, run_id, "resume").status_code, 303)
        self.assertEqual(browser.get(PREFIX + "/prefill").json()["run_id"], run_id)
        policy_file.unlink()
        self.assertEqual(browser.get(PREFIX + "/prefill").status_code, 204)
        self.assertEqual(self.recover(browser, run_id, "progress").status_code, 404)

    def test_pinned_worker_start_receipt_counts_execution_after_retries(self):
        browser, _, _ = self.pinned_browser(pilot=False)
        handoff, _ = self.sign_in(browser)
        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            run_id = self.accept(browser, handoff).json()["run_id"]
            self.assertTrue(self.job_started.wait(5))
            self.assertEqual(self.accept(browser, handoff).json()["run_id"], run_id)
            self.assertEqual(self.recover(browser, run_id, "progress").json()["run_id"], run_id)
        self.assertEqual(self.jobs, [run_id])
        digest = sha256(run_id.encode("ascii")).hexdigest()
        self.assertEqual([record.getMessage() for record in captured.records],
                         [f"NICO_REQUESTER_WORKER_START_V1 run_sha256={digest}"])

    def test_withdrawn_pinned_policy_stops_the_admitted_worker_before_execution(self):
        from nico import comprehensive_browser_continuation_dispatch_v1 as dispatcher

        browser, _, policy_file = self.pinned_browser(pilot=False)
        handoff, _ = self.sign_in(browser)
        entered, release, finished = Event(), Event(), Event()
        acquire = dispatcher._distributed_run_lock

        @contextmanager
        def held_lock(controller, run_id):
            with acquire(controller, run_id) as acquired:
                entered.set()
                try:
                    yield release.wait(5) and acquired
                finally:
                    finished.set()

        with patch.object(dispatcher, "_distributed_run_lock", held_lock), self.assertNoLogs("uvicorn.error", level="INFO"):
            try:
                accepted = self.accept(browser, handoff)
                self.assertEqual(accepted.status_code, 200, accepted.text)
                self.assertTrue(entered.wait(5))
                policy_file.unlink()
            finally:
                release.set()
            self.assertTrue(finished.wait(5))
        self.assertEqual(self.starts, [accepted.json()["run_id"]])
        self.assertEqual(self.jobs, [])

    def test_queued_ordinary_work_requires_current_github_standing_on_accept_and_resume(self):
        from nico import comprehensive_browser_continuation_dispatch_v1 as dispatcher

        browser, _, _ = self.pinned_browser(pilot=False)
        handoff, _ = self.sign_in(browser)
        acquire = dispatcher._distributed_run_lock

        def withdraw_before_worker_entry(action, withdraw):
            entered, release = Event(), Event()
            threads = []

            @contextmanager
            def held_lock(controller, run_id):
                with acquire(controller, run_id) as acquired:
                    threads.append(current_thread())
                    entered.set()
                    yield release.wait(5) and acquired

            with patch.object(dispatcher, "_distributed_run_lock", held_lock):
                try:
                    response = action()
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertTrue(entered.wait(5))
                    withdraw()
                finally:
                    release.set()
                threads[0].join(timeout=5)
                self.assertFalse(threads[0].is_alive())
            self.assertEqual(self.jobs, [])
            return response.json()["run_id"]

        def revoke_provider():
            self.github.revoked.add(OWNER)

        run_id = withdraw_before_worker_entry(lambda: self.accept(browser, handoff), revoke_provider)
        self.github.revoked.remove(OWNER)
        self.assertEqual(self.recover(browser, run_id, "resume").status_code, 303)

        def progress():
            return browser.post(PREFIX + "/progress", headers={"Origin": ORIGIN}, json={"run_id": run_id})

        self.assertEqual(withdraw_before_worker_entry(progress, revoke_provider), run_id)
        self.github.revoked.remove(OWNER)

        def expire():
            self.now += PREFILL_TTL_SECONDS + 1

        self.assertEqual(withdraw_before_worker_entry(progress, expire), run_id)
        self.assertEqual(progress().status_code, 401)

        def recover_progress():
            return self.recover(browser, run_id, "progress")

        self.assertEqual(withdraw_before_worker_entry(recover_progress, lambda: self.start(browser)), run_id)
        self.assertEqual(recover_progress().json()["run_id"], run_id)
        self.assertTrue(self.job_started.wait(5))
        self.assertEqual((self.starts, self.jobs), ([run_id], [run_id]))

    def test_pinned_accept_callback_can_resume_on_a_replacement_worker(self):
        first, _, _ = self.pinned_browser(pilot=False)
        handoff, _ = self.sign_in(first)
        run_id = first.get(PREFIX + "/prefill").json()["request_run_id"]
        second, _, _ = self.pinned_browser(pilot=False)
        second.cookies.update(first.cookies)
        self.assertEqual(self.accept(second, handoff).status_code, 401)
        started = second.post(PREFIX + "/recover", headers={"Origin": ORIGIN}, json={
            "action": "accept", "run_id": run_id, "locale": FORM["locale"],
            "terms_shown": FORM["terms_shown"], "handoff_id": handoff,
        })
        self.assertEqual(started.status_code, 200, started.text)
        state = parse_qs(urlsplit(started.json()["authorization_url"]).query)["state"][0]
        completed = second.get(PREFIX + "/callback", params={"state": state, "code": "owner"})
        self.assertEqual(completed.status_code, 303, completed.text)
        self.assertTrue(self.job_started.wait(5))
        self.assertEqual(second.get(PREFIX + "/prefill").json()["run_id"], run_id)
        self.assertEqual((self.starts, self.jobs), ([run_id], [run_id]))
        with sqlite3.connect(self.path) as db:
            contents = "\n".join(db.iterdump())
            self.assertFalse(any(token in contents for token in self.github.tokens.values()))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nico_comprehensive_intake_reservations").fetchone(), (1,))

    def test_pinned_recovery_refuses_another_authorized_ordinary_requester(self):
        # Another existing ordinary run remains out of scope even for its original requester.
        original, _ = self.sign_in(self.owner, "colleague")
        run_id = self.accept(self.owner, original).json()["run_id"]
        self.assertTrue(self.job_started.wait(5))

        for pilot in (True, False):
            browser, _, _ = self.pinned_browser(pilot=pilot)
            for action, locale in (("resume", "en"), ("progress", "en"),
                                   ("download", "en"), ("download", "es-MX")):
                with self.subTest(pilot=pilot, action=action, locale=locale):
                    callback = self.recover(browser, run_id, action, locale=locale, code="colleague")
                    self.assertEqual(callback.status_code, 404)
                    self.assertNotIn(run_id, callback.text)
        self.assertEqual((self.starts, self.jobs), ([run_id], [run_id]))

    def test_pilot_and_ordinary_runs_stay_separate_for_the_same_actor_and_intent(self):
        # Share even the application key and physical store for this cross-mode regression.
        pilot, _, _ = self.pinned_browser()
        ordinary_handoff, _ = self.sign_in(self.owner)
        pilot_handoff, _ = self.sign_in(pilot)
        ordinary_id = self.accept(self.owner, ordinary_handoff).json()["run_id"]
        pilot_id = self.accept(pilot, pilot_handoff).json()["run_id"]
        self.assertNotEqual(ordinary_id, pilot_id)
        for browser, own_id, foreign_id in ((pilot, pilot_id, ordinary_id), (self.owner, ordinary_id, pilot_id)):
            cookie_copy = self.browser(self.app if browser is pilot else pilot.app)
            cookie_copy.cookies.update(browser.cookies)
            self.assertEqual(cookie_copy.get(PREFIX + "/prefill").status_code, 204)
            store = RequesterReportStore(lambda: sqlite3.connect(self.path), dialect="sqlite", pilot=browser is pilot)
            principal = Principal("https://github.com", str(OWNER))
            self.assertEqual(store.bound_run(own_id, principal).run_id, own_id)
            with self.assertRaises(DownloadUnavailable):
                store.bound_run(foreign_id, principal)
        self.assertEqual(self.recover(pilot, ordinary_id, "resume").status_code, 404)
        self.assertCountEqual(self.starts, [ordinary_id, pilot_id])

    def test_pilot_withdrawal_blocks_recovery_progress_and_both_downloads(self):
        browser, _, policy_file = self.pinned_browser()
        handoff, _ = self.sign_in(browser)
        accepted = self.accept(browser, handoff)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        run_id = accepted.json()["run_id"]
        self.assertTrue(self.job_started.wait(5))
        headers = {"Origin": ORIGIN}

        self.assertEqual(self.recover(browser, run_id, "resume").status_code, 303)
        self.assertEqual(browser.get(PREFIX + "/prefill").json()["run_id"], run_id)
        self.assertEqual(browser.post(PREFIX + "/progress", headers=headers, json={"run_id": run_id}).status_code, 200)
        policy_file.unlink()
        self.assertEqual(browser.get(PREFIX + "/prefill").status_code, 204)
        for action, locale in (("progress", "en"), ("download", "en"), ("download", "es-MX")):
            with self.subTest(action=action, locale=locale):
                body = {"run_id": run_id, **({"locale": locale} if action == "download" else {})}
                self.assertEqual(browser.post(PREFIX + "/" + action, headers=headers, json=body).status_code, 401)
                self.assertEqual(self.recover(browser, run_id, action, locale=locale).status_code, 404)
        self.assertEqual(self.recover(browser, run_id, "resume").status_code, 404)
        self.assertEqual((self.starts, self.jobs), ([run_id], [run_id]))

    def test_callback_replay_and_concurrent_accept_share_one_bound_ordinary_run(self):
        handoff, params = self.sign_in(self.owner)
        self.assertEqual(self.owner.get(PREFIX + "/callback", params=params).status_code, 403)
        self.assertEqual(self.github.exchanges, 1)
        self.assertEqual(self.starts, [])
        self.assertEqual(self.jobs, [])
        other_tab = self.browser()
        other_tab.cookies.update(self.owner.cookies)
        start = Barrier(2)

        def tap(browser):
            start.wait(timeout=10)
            return self.accept(browser, handoff)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(tap, [self.owner, other_tab]))
        for response in responses:
            self.assertEqual(response.status_code, 200, response.text)
        accepted = responses[0].json()
        run_id = accepted["run_id"]
        self.assertRegex(run_id, r"^comprun_[0-9a-f]{32}$")
        self.assertEqual(responses[1].json(), accepted)
        self.assertEqual(self.owner.get(PREFIX + "/prefill").json()["run_id"], run_id)
        self.assertEqual(self.accept(self.owner, handoff).json(), accepted)
        fresh, _ = self.sign_in(self.owner)
        self.assertNotEqual(fresh, handoff)
        self.assertEqual(self.accept(self.owner, handoff).status_code, 403)
        self.assertEqual(self.accept(self.owner, fresh).json(), accepted)
        self.assertEqual(self.starts, [run_id])
        self.assertTrue(self.job_started.wait(5))
        self.assertEqual(self.jobs, [run_id])
        record = self.service.load_read_only(run_id)
        self.assertEqual(record["identity"]["commit_sha"], COMMIT)
        self.assertEqual(record["identity"]["repository"], FORM["repository"])
        reservation = self.service.load_public_intake(run_id)
        self.assertEqual((reservation["status"], reservation["attempt_count"]), ("accepted", 1))
        binding = reservation["payload"]["requester_binding"]
        for field, value in (("actor_id", OWNER), ("app_id", APP), ("installation_id", INSTALLATION),
                             ("repository_id", REPOSITORY), ("source_commit", COMMIT)):
            self.assertEqual(binding[field], value)
        self.assertRegex(binding["request_sha256"], r"^sha256:[a-f0-9]{64}$")
        self.assertNotIn(self.github.tokens[OWNER], repr(reservation))

    def test_lost_reservation_completion_reconciles_the_already_created_run(self):
        handoff, _ = self.sign_in(self.owner)
        with patch.object(self.service, "complete_public_intake", side_effect=ConnectionError("fixture interrupted")):
            first = self.accept(self.owner, handoff)
        self.assertEqual(first.status_code, 503)
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(self.jobs, [])
        run_id = self.starts[0]
        self.assertEqual(self.service.load_public_intake(run_id)["status"], "acquiring")
        retry = self.accept(self.owner, handoff)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json(), {"run_id": run_id})
        self.assertTrue(self.job_started.wait(5))
        self.assertEqual(self.jobs, [run_id])
        self.assertEqual(self.starts, [run_id])
        self.assertEqual(self.service.load_public_intake(run_id)["status"], "accepted")

    def test_verified_retry_after_lost_create_receipt_uses_the_committed_run(self):
        handoff, _ = self.sign_in(self.owner)
        controller = self.app.state.comprehensive_api_controller
        create = controller.start

        def lose_create_receipt(payload):
            create(payload)
            raise ConnectionError("fixture lost the committed create receipt")

        with patch.object(controller, "start", lose_create_receipt):
            first = self.accept(self.owner, handoff)
        self.assertEqual(first.status_code, 503)
        run_id, = self.starts
        failed = self.service.load_public_intake(run_id)
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(failed["failure_retryable"])
        self.assertNotIn("human_evidence", failed["payload"])
        self.assertEqual(self.jobs, [])

        retry = self.accept(self.owner, handoff)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json(), {"run_id": run_id})
        self.assertTrue(self.job_started.wait(5))
        self.assertEqual(self.jobs, [run_id])
        self.assertEqual(self.starts, [run_id])
        complete = self.service.load_public_intake(run_id)
        self.assertEqual((complete["status"], complete["attempt_count"]), ("accepted", 2))
        self.assertEqual(complete["request_sha256"], failed["request_sha256"])
        self.assertEqual(complete["payload"], failed["payload"])

    def test_lost_dispatch_acknowledgment_retries_existing_job_and_run(self):
        handoff, _ = self.sign_in(self.owner)
        dispatch = ordinary.dispatch_browser_continuation

        def lose_ack(controller, *, run_id, payload):
            self.assertEqual(dispatch(controller, run_id=run_id, payload=payload)["status"], "dispatched")
            raise ConnectionError("fixture lost the dispatch acknowledgment")

        with patch.object(ordinary, "dispatch_browser_continuation", lose_ack):
            first = self.accept(self.owner, handoff)
        self.assertEqual(first.status_code, 503)
        self.assertNotIn("run_id", first.json())
        self.assertTrue(self.job_started.wait(5))
        self.github.commit = "e" * 40
        retry = self.accept(self.owner, handoff)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(self.jobs, [retry.json()["run_id"]])
        self.assertEqual(self.starts, self.jobs)

    def test_other_signed_in_admin_cannot_accept_or_restore_first_account_request(self):
        handoff, _ = self.sign_in(self.owner)
        colleague = self.browser()
        theirs, _ = self.sign_in(colleague, "colleague")
        self.assertNotEqual(theirs, handoff)
        denied = self.accept(colleague, handoff)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("run_id", denied.json())
        self.assertEqual(self.starts, [])
        accepted = self.accept(self.owner, handoff).json()
        self.assertNotIn(accepted["run_id"], colleague.get(PREFIX + "/prefill").text)
        path = "/assessment/comprehensive-run/" + accepted["run_id"]
        for method, suffix in (("GET", ""), ("POST", "/continue"), ("GET", "/localized-report/en/pdf")):
            with self.subTest(method=method, suffix=suffix):
                self.assertEqual(colleague.request(method, path + suffix).status_code, 404)
        legacy = "comprun_" + "e" * 32
        self.service.start(run_id=legacy, repository=FORM["repository"], commit_sha=COMMIT,
                           evidence_ledger_id="ledger_fixture", customer_id="fixture", project_id="legacy",
                           authorized=True)
        self.assertEqual(colleague.get("/assessment/comprehensive-run/" + legacy).status_code, 200)
        self.github.revoked.add(OWNER)
        denied = self.accept(self.owner, handoff)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("run_id", denied.json())
        self.assertEqual(self.starts, [accepted["run_id"]])

    def test_missing_authority_after_callback_rejects_read_write_and_attestation(self):
        handoff, _ = self.sign_in(self.owner)
        self.github.admin = False
        stranger = self.browser()
        response = stranger.get(PREFIX + "/callback", params={"state": self.start(stranger), "code": "colleague"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(stranger.get(PREFIX + "/prefill").status_code, 204)
        self.assertEqual(self.accept(self.owner, handoff).status_code, 403)
        self.assertEqual(self.starts, [])

    def test_advanced_default_branch_keeps_the_pending_form_on_its_original_commit(self):
        handoff, _ = self.sign_in(self.owner)
        self.github.commit = "d" * 40
        self.assertEqual(self.owner.get(PREFIX + "/prefill").status_code, 200)
        accepted = self.accept(self.owner, handoff)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        run_id = accepted.json()["run_id"]
        self.assertEqual(self.service.load_public_intake(run_id)["accepted_commit_sha"], COMMIT)
        self.assertEqual(self.starts, [run_id])

    def test_accepted_prefill_hides_saved_fields_without_current_repository_access(self):
        handoff, _ = self.sign_in(self.owner)
        run_id = self.accept(self.owner, handoff).json()["run_id"]
        self.github.revoked.add(OWNER)
        self.assertEqual(self.owner.get(PREFIX + "/prefill").status_code, 204)
        # The second worker only holds the original session's durable locator.
        other = FastAPI()
        self.install(other)
        resumed = self.browser(other)
        resumed.cookies.update(self.owner.cookies)
        self.assertEqual(resumed.get(PREFIX + "/prefill").json(),
                         {"run_id": run_id, "locale": FORM["locale"], "recovered": True})

    def test_pinned_repository_commit_and_installation_must_still_match(self):
        for name, changed in (
            ("repo_id", 79), ("installation", 35), ("visibility", "PRIVATE"), ("commit_objects", {}),
            ("commit_objects", {COMMIT: {"__typename": "Commit", "oid": "d" * 40}}),
            ("commit_objects", {COMMIT: {"__typename": "Tree", "oid": COMMIT}}),
        ):
            with self.subTest(name=name):
                handoff, _ = self.sign_in(self.owner)
                with patch.object(self.github, name, changed):
                    self.assertEqual(self.accept(self.owner, handoff).status_code, 403)
        self.assertEqual(self.starts, [])

    def test_unsupported_private_source_is_rejected_before_acceptance(self):
        for visibility in ("PRIVATE", "INTERNAL"):
            with self.subTest(visibility=visibility):
                self.github.visibility = visibility
                response = self.owner.get(PREFIX + "/callback",
                                          params={"state": self.start(self.owner), "code": "owner"})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(self.owner.get(PREFIX + "/prefill").status_code, 204)
        self.assertFalse(self.starts)

    def test_accept_denies_changed_terms_wrong_locale_and_browser_supplied_identity(self):
        handoff, _ = self.sign_in(self.owner)
        self.assertEqual(self.accept(self.owner, handoff, actor_id=OWNER).status_code, 400)
        self.assertEqual(self.accept(self.owner, handoff, locale="en").status_code, 403)
        stranger = self.browser()
        stranger.cookies.set("nico-specialist-session", "synthetic-specialist")
        self.assertEqual(self.accept(stranger, handoff).status_code, 403)
        self.terms = "ordinary-v2"
        restored = self.owner.get(PREFIX + "/prefill").json()
        self.assertFalse(restored["permission_attested"])
        self.assertNotIn("handoff_id", restored)
        self.assertEqual(self.accept(self.owner, handoff).status_code, 403)
        self.assertFalse(self.starts)

    def test_starting_another_account_on_second_worker_revokes_first_worker_session(self):
        handoff, _ = self.sign_in(self.owner)
        second_app = FastAPI()
        ordinary.register_comprehensive_api_routes(second_app, controller=self.app.state.comprehensive_api_controller)
        self.install(second_app)
        switched = self.browser(second_app)
        switched.cookies.update(self.owner.cookies)
        other_handoff, _ = self.sign_in(switched, "colleague")
        self.assertNotEqual(other_handoff, handoff)
        self.assertEqual(self.accept(self.owner, handoff).status_code, 403)
        self.assertEqual(self.owner.get(PREFIX + "/prefill").status_code, 204)
        self.assertFalse(self.starts)

    def test_expired_handoff_and_unbound_state_fail_closed(self):
        state = self.start(self.owner)
        stranger = self.browser()
        response = stranger.get(PREFIX + "/callback", params={"state": state, "code": "owner"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.github.exchanges, 0)
        handoff, _ = self.sign_in(self.owner)
        self.now += 24 * 3600
        self.assertEqual(self.accept(self.owner, handoff).status_code, 403)
        self.assertEqual(self.starts, [])

    def test_private_adapter_serves_only_bound_requester_and_exact_approved_edition(self):
        handoff, _ = self.sign_in(self.owner)
        accepted = self.accept(self.owner, handoff)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        run_id = accepted.json()["run_id"]
        binding = self.service.load_public_intake(run_id)["payload"]["requester_binding"]
        scope = RepositoryScope(binding["repository_id"], binding["installation_id"], binding["app_id"])
        recipient = Principal("https://github.com", str(binding["actor_id"]))
        artifacts = {Edition(run_id, "en"): sample_pdf("Synthetic English edition"),
                     Edition(run_id, "es-MX"): sample_pdf("Edición sintética en español de México")}
        snapshots = {}
        for edition, content in artifacts.items():
            seal = SealedPdf(sha256(content).hexdigest(), len(content))
            grant = Grant(recipient, edition, str(scope.repository_id), binding["source_commit"], seal)
            snapshots[edition] = DownloadSnapshot(grant, grant.repository_id, grant.source_commit, True, content)

        class ApprovedFixtureEditions:
            def read_active(self, principal, edition):
                # Supply the owner's real fixture grant even to the other admin.
                # The download adapter must enforce its recipient independently.
                return snapshots.get(edition)

        def read(actor, edition):
            return download_for_requester(
                self.provider, session=VerifiedSession(actor, self.github.tokens[actor]),
                scope=scope, edition=edition, store=ApprovedFixtureEditions(),
            )

        for edition, content in artifacts.items():
            answer = read(OWNER, edition)
            self.assertEqual(answer.content, content)
            self.assertEqual(answer.headers["Content-Language"], edition.locale)
            self.assertIn("private", answer.headers["Cache-Control"])
            self.assertIn("no-store", answer.headers["Cache-Control"])
            with self.assertRaises(DownloadUnavailable):
                read(COLLEAGUE, edition)
        spanish = Edition(run_id, "es-MX")
        english = Edition(run_id, "en")
        with self.assertRaises(DownloadUnavailable):
            read(OWNER, Edition("comprun_" + "f" * 32, "en"))
        with patch.dict(snapshots, {spanish: replace(snapshots[spanish], pdf_bytes=artifacts[english])}):
            with self.assertRaises(DownloadUnavailable):
                read(OWNER, spanish)
        self.github.revoked.add(OWNER)
        with self.assertRaises(DownloadUnavailable):
            read(OWNER, english)
