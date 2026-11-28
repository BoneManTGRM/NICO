from dataclasses import replace
from secrets import token_urlsafe
import sqlite3
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

from nico.self_serve_candidate.oauth_state import GithubAppFlow
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA, SqlOAuthStateStore
from nico.self_serve_candidate.prefill_browser_receipt import PrefillBrowserReceipts
from nico.self_serve_candidate.prefill_http import PrefillDependencies, requester_prefill_router
from nico.self_serve_candidate.prefill_session import RequesterBrowserSession, compose_requester_prefill
from nico.self_serve_candidate.provider_download import VerifiedSession
from nico.self_serve_candidate.prefill_store import SQLITE_SCHEMA as PREFILL_SCHEMA, SqlRequesterPrefill


ORIGIN = "https://app.example"
START = "/requester/self-serve/sign-in"
RETURN = "/requester/self-serve/callback"
FORM = {"repository": "https://github.com/Example/Project", "full_name": "María Núñez",
        "permission_attested": True, "terms_shown": "review-v1"}


class PrefillHTTP(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "pending.db"
        with sqlite3.connect(path) as conn:
            conn.execute(SQLITE_SCHEMA)
            conn.execute(PREFILL_SCHEMA)
        self.prefill_store = SqlRequesterPrefill(lambda: sqlite3.connect(path),
                                                 dialect="sqlite", clock=lambda: 100)
        flow = GithubAppFlow(SqlOAuthStateStore(lambda: sqlite3.connect(path), dialect="sqlite"),
                             configured_redirect=ORIGIN + RETURN, clock=lambda: 100)
        self.terms = "review-v1"
        self.handoffs = []
        self.exchanges = 0

        def exchange(code, _pending):
            self.exchanges += 1
            return VerifiedSession(13, "synthetic-session") if code == "fixture" else None

        def handoff(result):
            self.handoffs.append(result)
            return RedirectResponse(result.intake.assessment_path, status_code=303)

        self.app = FastAPI()
        self.client = TestClient(self.app, base_url=ORIGIN, follow_redirects=False)
        self.deps = PrefillDependencies(ORIGIN, "Example123", flow,
                                        lambda: self.terms, exchange, handoff)

    def install(self):
        self.app.include_router(requester_prefill_router(self.deps))

    def start(self, form=FORM):
        r = self.client.post(START, headers={"Origin": ORIGIN}, json=form)
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r.headers["cache-control"])
        self.assertIn("HttpOnly", r.headers["set-cookie"])
        self.assertNotIn("María", r.text)
        self.assertNotIn("Project", r.text + r.headers["set-cookie"])
        return parse_qs(urlsplit(r.json()["authorization_url"]).query)["state"][0]

    def test_app_is_unmounted_unless_explicitly_composed(self):
        self.assertEqual(self.client.post(START).status_code, 404)

    def test_private_handoff_fires_once_and_keeps_fields(self):
        self.install()
        state = self.start()
        wrong = TestClient(self.app, base_url=ORIGIN, follow_redirects=False)
        params = {"state": state, "code": "fixture"}
        self.assertEqual(wrong.get(RETURN, params=params).status_code, 403)
        r = self.client.get(RETURN, params=params)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/requester/assessment"))
        self.assertIn("no-store", r.headers["cache-control"])
        self.assertEqual(r.headers["referrer-policy"], "no-referrer")
        self.assertIn("Max-Age=0", r.headers["set-cookie"])
        self.assertNotIn("María", r.text)
        self.assertEqual(self.client.get(RETURN, params=params).status_code, 403)
        self.assertEqual(self.exchanges, 1)
        self.assertEqual(len(self.handoffs), 1)
        restored = self.handoffs[0].intake
        self.assertEqual(restored.full_name, FORM["full_name"])
        self.assertEqual(restored.repository, FORM["repository"])
        self.assertTrue(restored.permission_attested)

    def test_changed_terms_are_not_accepted_by_callback(self):
        self.install()
        state = self.start()
        self.terms = "review-v2"
        r = self.client.get(RETURN, params={"state": state, "code": "fixture"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(self.handoffs), 1)
        self.assertFalse(self.handoffs[0].intake.permission_attested)
        self.assertEqual(self.handoffs[0].intake.full_name, FORM["full_name"])

    def test_spanish_returns_to_fixed_spanish_path_after_terms_change(self):
        self.install()
        state = self.start({**FORM, "locale": "es-MX"})
        self.terms = "review-v2"
        r = self.client.get(RETURN, params={"state": state, "code": "fixture", "locale": "en"})
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/es/requester/assessment"))
        restored = self.handoffs[0].intake
        self.assertEqual(restored.repository, FORM["repository"])
        self.assertEqual(restored.full_name, FORM["full_name"])
        self.assertFalse(restored.permission_attested)

    def test_locale_cannot_supply_an_arbitrary_return_path(self):
        self.install()
        for locale in ("fr", "/es/requester/assessment", "//other.example", None):
            with self.subTest(locale=locale):
                r = self.client.post(START, headers={"Origin": ORIGIN},
                                     json={**FORM, "locale": locale})
                self.assertEqual(r.status_code, 400)
                self.assertNotIn("set-cookie", r.headers)

    def test_post_rejects_cross_origin_stale_terms_and_unchecked_permission(self):
        self.install()
        self.assertEqual(self.client.post(START, headers={"Origin": "https://other.example"},
                                          json=FORM).status_code, 403)
        self.assertEqual(self.client.post(START, headers={"Origin": ORIGIN},
                                          json={**FORM, "terms_shown": "old"}).status_code, 409)
        self.assertEqual(self.client.post(START, headers={"Origin": ORIGIN},
                                          json={**FORM, "permission_attested": False}).status_code, 400)
        self.assertNotIn("María", self.client.post(START, headers={"Origin": ORIGIN},
                         json={**FORM, "permission_attested": "true"}).text)

    def test_mounted_origin_must_match_fixed_callback(self):
        with self.assertRaisesRegex(ValueError, "callback"):
            requester_prefill_router(replace(self.deps, browser_origin="https://other.example"))

    def test_duplicate_binding_cookie_is_rejected_without_consuming_valid_attempt(self):
        self.install()
        state = self.start()
        bound = self.client.cookies.get("__Host-nico_requester_oauth")
        params = {"state": state, "code": "fixture"}
        repeated = "; ".join([f"__Host-nico_requester_oauth={bound}"] * 2)
        denied = self.client.get(RETURN, params=params, headers={"Cookie": repeated})
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("set-cookie", denied.headers)
        self.assertEqual(self.exchanges, 0)
        self.assertEqual(self.client.get(RETURN, params=params).status_code, 303)

    def test_prefill_is_unavailable_when_trusted_broker_is_not_configured(self):
        self.install()
        self.assertEqual(self.client.get("/requester/self-serve/prefill").status_code, 404)

    def test_exact_prefill_is_private_one_use_and_checks_current_terms(self):
        path = "/requester/self-serve/prefill"
        calls = []
        class Sessions:
            def issue(self, verified, response):
                self.binding = RequesterBrowserSession(verified.actor_id, token_urlsafe(32))
                response.set_cookie("__Host-example", self.binding.handle, secure=True, httponly=True)
                return self.binding

            def resolve(self, request):
                calls.append(1)
                return self.binding if request.cookies.get("__Host-example") == self.binding.handle else None

        self.app.include_router(compose_requester_prefill(self.deps, sessions=Sessions(),
                                                          store=self.prefill_store))
        state = self.start({**FORM, "locale": "es-MX"})
        callback = self.client.get(RETURN, params={"state": state, "code": "fixture"})
        self.assertEqual(callback.headers["location"], "/es/requester/assessment")
        self.assertNotIn("synthetic-session", str(callback.headers))
        self.assertNotIn("María", str(callback.headers))
        self.terms = "review-v2"
        self.assertEqual(self.client.get(path, headers={"sec-fetch-site": "same-site"}).status_code, 403)
        self.assertEqual(self.client.get(path, headers={"origin": "https://other.example"}).status_code, 403)
        self.assertEqual(self.client.get(path + "?repo=other").status_code, 400)
        self.assertEqual(calls, [])
        stranger = TestClient(self.app, base_url=ORIGIN)
        self.assertEqual(stranger.get(path).status_code, 204)
        answer = self.client.get(path, headers={"sec-fetch-site": "same-origin"})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.headers["cache-control"], "private, no-store")
        self.assertEqual(answer.headers["referrer-policy"], "no-referrer")
        self.assertEqual(answer.json(), {**FORM, "locale": "es-MX", "permission_attested": False})
        self.assertEqual(self.client.get(path).status_code, 204)


    def test_composed_handoff_rejects_mismatched_issuer_and_discards_cookie(self):
        class MismatchedSessions:
            def issue(self, verified, response):
                handle = token_urlsafe(32)
                response.set_cookie("__Host-example", handle, secure=True, httponly=True)
                return RequesterBrowserSession(verified.actor_id + 1, handle)

            def resolve(self, request):
                return None

        self.app.include_router(compose_requester_prefill(self.deps, sessions=MismatchedSessions(),
                                                          store=self.prefill_store))
        state = self.start()
        response = self.client.get(RETURN, params={"state": state, "code": "fixture"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("__Host-example", str(response.headers))
        self.assertNotIn("location", response.headers)


    def test_unavailable_store_does_not_send_redirect_or_session_cookie(self):
        class Sessions:
            def issue(self, verified, response):
                handle = token_urlsafe(32)
                response.set_cookie("__Host-example", handle, secure=True, httponly=True)
                return RequesterBrowserSession(verified.actor_id, handle)

            def resolve(self, request):
                return None

        class UnavailableStore:
            def stage(self, **fields):
                raise sqlite3.OperationalError("fixture database unavailable")

        self.app.include_router(compose_requester_prefill(self.deps, sessions=Sessions(),
                                                          store=UnavailableStore()))
        response = self.client.get(RETURN, params={"state": self.start(), "code": "fixture"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"reason": "prefill_unavailable"})
        self.assertNotIn("__Host-example", str(response.headers))
        self.assertNotIn("location", response.headers)


    def test_real_receipt_recovers_only_one_prefill_after_github_callback(self):
        path = "/requester/self-serve/prefill"
        sessions = PrefillBrowserReceipts(self.prefill_store)
        self.app.include_router(compose_requester_prefill(self.deps, sessions=sessions,
                                                          store=self.prefill_store))
        response = self.client.get(RETURN, params={
            "state": self.start({**FORM, "locale": "es-MX"}), "code": "fixture",
        })
        self.assertEqual((response.status_code, response.headers["location"]), (303, "/es/requester/assessment"))
        cookie = next(v for v in response.headers.get_list("set-cookie") if "requester_prefill" in v)
        self.assertNotIn("synthetic-session", cookie)
        self.assertNotIn("María", cookie)
        for attribute in ("Secure", "HttpOnly", "SameSite=strict", "Path=/", "Max-Age=120"):
            self.assertIn(attribute, cookie)
        pair = cookie.split(";", 1)[0]
        self.assertEqual(self.client.get(path, headers={"Cookie": pair + "; " + pair}).status_code, 204)
        other = TestClient(self.app, base_url=ORIGIN)
        self.assertEqual(other.get(path).status_code, 204)
        self.assertEqual(self.client.get(path).json(), {**FORM, "locale": "es-MX"})
        self.assertEqual(self.client.get(path).status_code, 204)
