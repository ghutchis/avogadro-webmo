"""Reading the stored token back."""

import pytest

from avogadro_webmo import config

CFG = {"url": "https://host.example/cgi-bin/webmo/rest.cgi", "username": "guest"}


class Keyring:
    def __init__(self, blob):
        self.blob = blob

    def get_password(self, service, account):
        return self.blob


@pytest.mark.parametrize(
    "blob",
    ["not json", "[]", '"text"', "7", '{"expires": "2999-01-01T00:00:00+00:00"}'],
)
def test_a_damaged_token_is_no_token(monkeypatch, blob):
    monkeypatch.setattr(config, "_keyring", lambda: Keyring(blob))
    assert config.load_token(CFG) is None


def test_a_stored_token_is_read_back():
    config.save_token(CFG, "tok", 1)
    assert config.load_token(CFG) == "tok"
