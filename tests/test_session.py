"""Renewing a session, against a fake server."""

import json

import pytest
import requests

from avogadro_webmo import config, session
from avogadro_webmo.client import WebMOAuthError

CFG = {
    **config.DEFAULTS,
    "url": "https://host.example/cgi-bin/webmo/rest.cgi",
    "username": "guest",
}


class Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.ok = status_code < 400
        self.text = json.dumps(payload)
        self._payload = payload

    def json(self):
        return self._payload


class Server:
    """Accepts only the token in `good`; login hands out "new"."""

    def __init__(self, good="new", password="secret"):
        self.good = good
        self.password = password
        self.logins = 0
        self.tokens = []

    def request(self, method, url, params=None, data=None, timeout=None):
        if url.endswith("/sessions"):
            self.logins += 1
            if data["password"] != self.password:
                return Response(401, {"error": "Invalid username or password"})
            return Response(200, {"token": "new"})
        self.tokens.append(params["token"])
        if params["token"] != self.good:
            return Response(401, {"error": "Invalid token"})
        return Response(200, {"jobs": [1]})


@pytest.fixture
def stored(monkeypatch):
    """A stored token the server has dropped, and the password."""
    secrets = {"token": "old", "password": "secret", "saved": []}
    monkeypatch.setattr(config, "load_token", lambda cfg: secrets["token"])
    monkeypatch.setattr(config, "load_password", lambda cfg: secrets["password"])
    monkeypatch.setattr(
        config, "save_token", lambda cfg, token, hours: secrets["saved"].append(token)
    )
    return secrets


def serve(monkeypatch, **kwargs):
    server = Server(**kwargs)
    monkeypatch.setattr(
        requests.Session, "request", lambda _, *a, **k: server.request(*a, **k)
    )
    return server


def test_a_dropped_session_is_renewed_and_the_request_repeated(stored, monkeypatch):
    server = serve(monkeypatch)
    assert session.connect(CFG).jobs() == [1]
    assert server.logins == 1
    assert server.tokens == ["old", "new"]
    assert stored["saved"] == ["new"]


def test_a_session_is_renewed_only_once(stored, monkeypatch):
    server = serve(monkeypatch, good="none")
    with pytest.raises(WebMOAuthError, match="Invalid token"):
        session.connect(CFG).jobs()
    assert server.logins == 1
    assert server.tokens == ["old", "new"]


def test_without_a_password_the_session_has_expired(stored, monkeypatch):
    stored["password"] = None
    serve(monkeypatch)
    with pytest.raises(WebMOAuthError, match="expired"):
        session.connect(CFG).jobs()


@pytest.mark.parametrize("token", ["old", None])
def test_a_refused_password_is_explained(stored, monkeypatch, token):
    stored["token"] = token
    serve(monkeypatch, password="changed")
    with pytest.raises(WebMOAuthError, match="refused the stored password"):
        session.connect(CFG).jobs()
