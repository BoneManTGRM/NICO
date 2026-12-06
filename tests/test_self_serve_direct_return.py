"""The two host cookies grant distinct, short-lived capabilities."""
from base64 import urlsafe_b64encode
from contextlib import closing
from hashlib import sha256
import json
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit
import sqlite3
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from nico.self_serve_candidate.direct_return import COOKIE, DirectReturn
from nico.self_serve_candidate.oauth_state import GithubAppFlow
from nico.self_serve_candidate.oauth_state_store import SQLITE_SCHEMA
from nico.self_serve_candidate.pending_intake import PendingIntake
from nico.self_serve_candidate.provider_download import VerifiedSession


def test_one_use_browser_bound_handoff(tmp_path):
    def connect():
        return sqlite3.connect(tmp_path / "state")
    with closing(connect()) as conn:
        conn.execute(SQLITE_SCHEMA)
        conn.commit()
    direct = DirectReturn(connect, dialect="sqlite", front="https://nico.front.test", backend="https://nico.back.test",
                          client_id="app123", secret="private", clock=lambda: 50.0)
    exchanges = []
    def exchange(code, pending):
        exchanges.append((code, pending.verifier))
        return VerifiedSession(17, "server_only")
    deps = SimpleNamespace(client_id="app123", flow=GithubAppFlow(direct, configured_redirect=direct.callback,
                           clock=direct.clock), exchange=exchange, terms_revision=lambda: "v1")
    intake = PendingIntake("Owner/Project", "Owner", True, "v1")
    prepared = direct.prepare(intake)
    launch = json.loads(prepared.body)["launch"]
    finish = SimpleCookie(prepared.headers["set-cookie"])[COOKIE].value
    assert finish != launch
    start = direct.launch(launch, deps)
    with pytest.raises(ValueError):
        direct.launch(launch, deps)
    binding = SimpleCookie(start.headers["set-cookie"])["__Host-nico_requester_oauth"].value
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["redirect_uri"] == [direct.callback]
    assert query["code_challenge_method"] == ["S256"]
    state = query["state"][0]
    request = Request({"type": "http", "query_string": ("code=single_use_code&state=" + state).encode()})
    with pytest.raises(ValueError):
        direct.receive(request, [finish], deps)
    redirect = direct.receive(request, [binding], deps)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "https://nico.front.test/requester/self-serve/complete"
    assert not exchanges
    with closing(connect()) as conn:
        sealed, = conn.execute("SELECT intake_json FROM nico_self_serve_oauth_pending").fetchone()
        assert all(field not in sealed for field in ("single_use_code", "Owner/Project", state, finish))
    with pytest.raises(ValueError):
        direct.receive(request, [binding], deps)
    with pytest.raises(ValueError):
        direct.redeem(binding, deps)
    assert direct.redeem(finish, deps).intake == intake
    with pytest.raises(ValueError):
        direct.redeem(finish, deps)
    assert len(exchanges) == 1
    assert query["code_challenge"] == [
        urlsafe_b64encode(sha256(exchanges[0][1].encode()).digest()).decode().rstrip("=")]
