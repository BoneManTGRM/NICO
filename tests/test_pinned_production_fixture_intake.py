import importlib
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts import comprehensive_fresh_browser_matrix_v1 as matrix
from scripts.nico_production_ci_fixture import fixture_identity


FIXTURE_URL, FIXTURE_COMMIT, _ = fixture_identity()
FIXTURE = (FIXTURE_URL, FIXTURE_COMMIT)
INTAKE_URL = "https://app.nicoaudit.com/api/nico/assessment/comprehensive-intake"


@pytest.fixture
def spanish(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    try:
        importlib.import_module("playwright.sync_api")
    except ModuleNotFoundError:
        api = ModuleType("playwright.sync_api")
        api.Browser = api.Page = object
        api.sync_playwright = Mock(side_effect=AssertionError("Unexpected live browser"))
        monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
        monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    return importlib.import_module("spanish_comprehensive_live_acceptance_v3")


def submit(spanish, body, url=INTAKE_URL):
    page = Mock()
    spanish.base._install_reserved_proof_scope(page, fixture=FIXTURE)
    pattern, handle = page.route.call_args.args
    assert pattern.search(url)
    route = Mock()
    handle(route, SimpleNamespace(method="POST", url=url, post_data=body, headers={}))
    return route


def fixture_post(**changes):
    return json.dumps({
        "repository": FIXTURE_URL.removeprefix("https://github.com/"), "provider": "github",
        "expected_commit_sha": FIXTURE_COMMIT, **changes,
    })


def test_pinned_intake_forwards_ui_coordinates_and_immutable_commit(spanish):
    route = submit(spanish, fixture_post())
    route.abort.assert_not_called()
    route.continue_.assert_called_once()
    body = json.loads(route.continue_.call_args.kwargs["post_data"])
    assert body == {
        **json.loads(fixture_post()), "customer_id": spanish.base.PROOF_CUSTOMER_ID,
        "project_id": spanish.base.PROOF_PROJECT_ID,
    }


@pytest.mark.parametrize("body,url", [
    (fixture_post(repository="another-owner/another-project"), INTAKE_URL),
    (fixture_post(provider="gitlab"), INTAKE_URL),
    (fixture_post(expected_commit_sha=None), INTAKE_URL),
    (fixture_post(expected_commit_sha="4" * 40), INTAKE_URL),
    ("[]", INTAKE_URL), ("{", INTAKE_URL),
    (fixture_post(), INTAKE_URL.replace("app.nicoaudit.com", "example.invalid")),
    (fixture_post(), INTAKE_URL + "?ref=elsewhere"),
])
def test_incorrect_pinned_intake_aborts_before_forwarding(spanish, body, url):
    route = submit(spanish, body, url)
    route.continue_.assert_not_called()
    route.abort.assert_called_once_with("blockedbyclient")


def test_production_rejects_other_repository_before_opening_browser(spanish, monkeypatch):
    monkeypatch.setenv("NICO_REQUIRE_PINNED_PRODUCTION_FIXTURE", "1")
    browser = Mock()
    with pytest.raises(ValueError, match="reviewed fixture"):
        spanish._commercial_spanish_run_proof(browser, SimpleNamespace(repository="another/repo"))
    browser.new_context.assert_not_called()


class NavigationObserved(Exception):
    pass


@pytest.mark.parametrize("variant", ["supplied", "excluded", *matrix.CELLS])
def test_each_fresh_intake_navigation_requests_pinned_commit(spanish, variant, monkeypatch, tmp_path):
    browser = Mock()
    page = browser.new_context.return_value.new_page.return_value
    page.goto.side_effect = NavigationObserved
    args = SimpleNamespace(
        repository=FIXTURE_URL, frontend_url=matrix.ORIGIN, expected_sha="a" * 40,
        source_workflow_run_id="123", source_workflow_run_attempt="1",
        output=tmp_path / "proof.json", navigation_timeout_ms=10,
    )
    with pytest.raises(NavigationObserved):
        if isinstance(variant, str):
            monkeypatch.setenv(spanish.ENGAGEMENT_PROOF_FIXTURE_ENV, variant)
            spanish._commercial_spanish_run_proof(browser, args)
        else:
            playwright = Mock()
            getattr(playwright, variant[1]).launch.return_value = browser
            matrix.run_cell(playwright, "", variant, args, FIXTURE, {})
    target = urlsplit(page.goto.call_args.args[0])
    assert parse_qs(target.query)["expected_commit_sha"] == [FIXTURE_COMMIT]
    assert target.fragment == "assessment"
    page.route.assert_called_once()
