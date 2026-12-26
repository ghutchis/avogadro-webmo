import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from avogadro_webmo import cache, config  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No test may reach the user's config, cache or keychain, or the network."""
    monkeypatch.setattr(config, "config_path", lambda: tmp_path / "webmo.json")
    monkeypatch.setattr(
        config, "token_fallback_path", lambda: tmp_path / "webmo-token.json"
    )
    monkeypatch.setattr(config, "_keyring", lambda: None)
    monkeypatch.setattr(
        cache.platformdirs, "user_cache_dir", lambda *args: str(tmp_path / "cache")
    )

    def no_network(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr("requests.Session.request", no_network)
