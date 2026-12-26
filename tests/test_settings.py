"""Signing in from Server Settings, against a fake server and keychain."""

import json

import pytest
import requests

from avogadro_webmo import cache, config, jobs, settings

OLD = {"url": "https://old.example/cgi-bin/webmo/rest.cgi", "username": "guest"}
NEW_URL = "https://new.example/cgi-bin/webmo/rest.cgi"


class Keyring:
    def __init__(self):
        self.secrets = {}

    def set_password(self, service, account, value):
        self.secrets[account] = value

    def get_password(self, service, account):
        return self.secrets.get(account)

    def delete_password(self, service, account):
        del self.secrets[account]


class Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.ok = status_code < 400
        self.text = json.dumps(payload)
        self._payload = payload

    def json(self):
        return self._payload


class Server:
    def __init__(self):
        self.password = "secret"
        self.asked = []
        self.listing_fails = None

    def request(self, method, url, params=None, data=None, timeout=None):
        if url.endswith("/status"):
            return Response(200, {"version": "26.0"})
        if url.endswith("/sessions"):
            if data["password"] != self.password:
                return Response(401, {"error": "Invalid username or password"})
            return Response(200, {"token": "new"})
        if url.endswith("/jobs"):
            if self.listing_fails:
                raise self.listing_fails
            return Response(200, {"jobs": [2, 1]})
        number = int(url.rsplit("/", 1)[1])
        self.asked.append(number)
        properties = {"jobNumber": number, "jobStatus": "complete"}
        return Response(200, {"properties": properties})


@pytest.fixture
def server(monkeypatch):
    fake = Server()
    monkeypatch.setattr(
        requests.Session, "request", lambda _, *a, **k: fake.request(*a, **k)
    )
    return fake


@pytest.fixture
def keyring(monkeypatch):
    fake = Keyring()
    monkeypatch.setattr(config, "_keyring", lambda: fake)
    return fake


def sign_in(url=NEW_URL, username="guest", password="secret"):
    return settings.run(
        {
            "options": {
                "Server URL": url,
                "Username": username,
                "Password": password,
            }
        }
    )


@pytest.fixture
def old_account(keyring):
    config.save_config(OLD)
    config.save_password(OLD, "old-secret")
    config.save_token(OLD, "old-token", 24)
    path = cache.cache_path(OLD)
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    return path


def test_a_failed_sign_in_keeps_the_old_account(server, keyring, old_account):
    secrets = dict(keyring.secrets)
    stored = config.load_config()
    sign_in(password="wrong")
    assert keyring.secrets == secrets
    assert config.load_config() == stored
    assert old_account.exists()


def test_a_successful_sign_in_forgets_the_old_account(server, keyring, old_account):
    sign_in()
    assert not old_account.exists()
    assert not any(OLD["url"] in account for account in keyring.secrets)
    assert config.load_config()["url"] == NEW_URL
    assert config.load_token(config.load_config()) == "new"


def test_a_token_file_survives_forgetting_the_old_account(server):
    config.save_config(OLD)
    sign_in()
    assert config.load_token(config.load_config()) == "new"


@pytest.mark.parametrize(
    "options",
    [
        {"url": ""},
        {"username": ""},
        {"password": ""},
        {"password": "wrong"},
    ],
)
def test_a_failed_sign_in_is_an_error(server, keyring, options):
    assert list(sign_in(**options)) == ["error"]


@pytest.mark.parametrize(
    "url, key",
    [
        ("http://new.example", "warning"),
        ("https://new.example", "message"),
        ("http://localhost:8080", "message"),
        ("http://127.0.0.1", "message"),
        ("http://[::1]/webmo", "message"),
    ],
)
def test_plain_http_is_warned_about(server, keyring, url, key):
    result = sign_in(url=url)
    assert list(result) == [key]
    assert "Connected to WebMO" in result[key]
    assert ("unencrypted" in result[key]) == (key == "warning")


def test_nothing_reaches_stdout_unasked(server, keyring, monkeypatch, capsys):
    monkeypatch.delenv("AVO_PROGRESS_PROTOCOL", raising=False)
    sign_in()
    assert capsys.readouterr().out == ""


def test_progress_is_reported_when_asked(server, keyring, monkeypatch, capsys):
    monkeypatch.setenv("AVO_PROGRESS_PROTOCOL", "1")
    sign_in()
    lines = capsys.readouterr().out.splitlines()
    updates = [json.loads(line)["avogadro"] for line in lines]
    assert [(u["value"], u["maximum"]) for u in updates] == [(0, 2), (1, 2)]
    assert updates[0]["message"] == "Listing recent jobs…"


def test_signing_in_fills_the_cache_for_open_job(server, keyring):
    sign_in()
    assert server.asked == [2, 1]
    server.asked.clear()
    table = jobs.user_options({})["userOptions"]["Job"]
    assert len(table["rows"]) == 2
    assert server.asked == []


@pytest.mark.parametrize(
    "failure", [requests.ConnectionError("gone"), RuntimeError("bug")]
)
def test_a_failed_listing_still_signs_in(server, keyring, failure):
    server.listing_fails = failure
    assert "Connected to WebMO" in sign_in()["message"]


def test_the_account_is_saved_before_listing(server, keyring):
    server.listing_fails = KeyboardInterrupt()  # Cancel, near enough
    with pytest.raises(KeyboardInterrupt):
        sign_in()
    cfg = config.load_config()
    assert cfg["url"] == NEW_URL
    assert config.load_token(cfg) == "new"
    assert config.load_password(cfg) == "secret"


def test_changing_settings_alone_lists_with_the_session(server, keyring):
    sign_in()
    cache.forget(config.load_config())
    server.asked.clear()
    result = sign_in(password="")
    assert result == {
        "message": f"Settings saved.\nguest @ {NEW_URL}\nWebMO 26.0."
    }
    assert server.asked == [2, 1]


def test_changing_settings_without_a_session_warns(server, keyring):
    config.save_config({"url": NEW_URL, "username": "guest"})
    assert "no current session" in sign_in(password="")["warning"]
