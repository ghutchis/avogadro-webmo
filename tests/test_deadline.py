"""The whole listing fits its budget, and keeps what it managed to fetch."""

import json

import pytest
import requests

from avogadro_webmo import cache, config, jobs

CFG = {
    **config.DEFAULTS,
    "url": "https://host.example/cgi-bin/webmo/rest.cgi",
    "username": "guest",
}
BUDGET = jobs.FETCH_BUDGET_SECONDS


class Response:
    status_code = 200
    ok = True

    def __init__(self, payload):
        self.text = json.dumps(payload)
        self._payload = payload

    def json(self):
        return self._payload


class SlowServer:
    """Each request takes a while of fake time, and honors its timeout."""

    def __init__(self, numbers, login=0.0, job=0.0):
        self.numbers = list(numbers)
        self.login = login
        self.job = job
        self.now = 1000.0
        self.asked = []
        self.kill_at = None

    def request(self, method, url, params=None, data=None, timeout=None):
        connect, read = timeout
        assert connect + read <= self.deadline - self.now + 1e-9
        path = url.removeprefix(CFG["url"])
        if path == "/sessions":
            seconds, payload = self.login, {"token": "new"}
        elif path == "/jobs":
            seconds, payload = 0.0, {"jobs": self.numbers}
        else:
            number = int(path.rsplit("/", 1)[1])
            if number == self.kill_at:
                raise KeyboardInterrupt
            self.asked.append(number)
            seconds = self.job
            payload = {"properties": {"jobNumber": number, "jobStatus": "complete"}}
        if seconds > read:
            self.now += read
            raise requests.ReadTimeout("too slow")
        self.now += seconds
        return Response(payload)

    def open(self):
        """One activation of the menu item: (job numbers listed, status)."""
        self.deadline = self.now + BUDGET
        self.asked = []
        options = jobs.user_options({})["userOptions"]
        assert self.now <= self.deadline + 1e-9
        rows = options.get("Job", {}).get("rows", [])
        return [int(row[0]) for row in rows], options["Status"]["default"]


@pytest.fixture
def serve(monkeypatch):
    config.save_config(CFG)
    monkeypatch.setattr(config, "load_password", lambda cfg: "secret")

    def start(*args, **kwargs):
        server = SlowServer(*args, **kwargs)
        monkeypatch.setattr(jobs.time, "monotonic", lambda: server.now)
        monkeypatch.setattr(
            requests.Session, "request", lambda _, *a, **k: server.request(*a, **k)
        )
        return server

    return start


def test_signing_in_and_fetching_share_one_budget(serve):
    server = serve([5, 4, 3, 2, 1], login=8.0, job=5.0)
    listed, status = server.open()
    assert listed == [5, 4]
    assert "Stopped after 20 s; reopen to list the rest." in status


def test_reopening_continues_where_it_stopped(serve):
    server = serve([5, 4, 3, 2, 1], job=8.0)
    assert server.open()[0] == [5, 4]
    listed, _ = server.open()
    assert listed == [5, 4, 3, 2]
    assert 5 not in server.asked and 4 not in server.asked


def test_cached_jobs_are_listed_after_time_is_up(serve):
    server = serve([3, 2, 1], job=30.0)
    memo = cache.JobCache.load(CFG)
    memo.put(1, {"jobNumber": 1, "jobStatus": "complete"})
    listed, status = server.open()
    assert listed == [1]
    assert "Stopped" in status


def test_a_request_cut_short_counts_as_truncated(serve):
    # Times out with some of the budget still left.
    server = serve([1], job=30.0)
    listed, status = server.open()
    assert server.now < server.deadline
    assert listed == []
    assert "Stopped" in status


def test_a_killed_listing_keeps_what_it_fetched(serve):
    server = serve([3, 2, 1])
    server.kill_at = 1
    with pytest.raises(KeyboardInterrupt):
        server.open()
    assert sorted(cache.JobCache.load(CFG).entries) == ["2", "3"]
