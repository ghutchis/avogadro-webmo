"""The table payload and the row the picker sends back."""

import json

import pytest

from avogadro_webmo import jobs
from avogadro_webmo.client import WebMOAuthError, WebMOError

METADATA = {
    1963207: {
        "jobNumber": 1963207,
        "jobName": "H2N",
        "jobDescription": "Molecular Energy",
        "jobEngine": "gaussian",
        "jobDate": "9/1/2026 18:27",
        "jobStatus": "complete",
    },
    1963200: {
        "jobNumber": 1963200,
        "jobName": "CH2O",
        "jobDescription": "Geometry Optimization",
        "jobEngine": "mopac",
        "jobDate": "9/1/2026 17:44",
        "jobStatus": "running",
    },
}

RESULTS = {
    "schema_name": "QC_JSON",
    "symbols": ["N", "H", "H"],
    "geometry": [0, 0, 0.137281, 0, 0.873651, -0.480484, 0, -0.873651, -0.480484],
    "connectivity": [[1, 2, 1], [1, 3, 1]],
    "properties": {
        "method_energy_name": "HF",
        "uhf_energy": {"units": "Hartree", "value": -55.2},
    },
}


class FakeClient:
    def __init__(self, numbers=(1963207, 1963200)):
        self.numbers = list(numbers)
        self.filters = None

    def jobs(self, **filters):
        self.filters = filters
        return self.numbers

    def job(self, number):
        return METADATA[int(number)]

    def results(self, number):
        return json.loads(json.dumps(RESULTS))


@pytest.fixture
def offline(monkeypatch, tmp_path):
    client = FakeClient()
    monkeypatch.setattr(jobs, "connect", lambda *args: client)
    monkeypatch.setattr(jobs.cache, "cache_path", lambda cfg: tmp_path / "jobs.json")
    monkeypatch.setattr(
        jobs.config,
        "load_config",
        lambda: {**jobs.config.DEFAULTS, "url": "u", "username": "guest"},
    )
    return client


def test_the_table_is_selectable_sortable_and_row_shaped(offline):
    table = jobs.user_options({})["userOptions"]["Job"]
    assert table["type"] == "table"
    assert table["selectable"] is True
    assert table["sortable"] is True
    assert table["headers"] == jobs.HEADERS
    assert table["rows"][0] == [
        "1963207",
        "H2N",
        "Molecular Energy",
        "gaussian",
        "9/1/2026 18:27",
    ]
    # Every row has to match the header width, or cells land under the wrong
    # column once the user sorts.
    assert all(len(row) == len(jobs.HEADERS) for row in table["rows"])


def test_only_completed_becomes_a_server_side_filter(offline):
    jobs.user_options({})
    assert offline.filters == {"status": "complete"}


def test_a_failure_still_produces_a_form_not_an_empty_dialog(monkeypatch):
    def refuse(*args):
        raise WebMOAuthError("The WebMO session has expired.")

    monkeypatch.setattr(jobs, "connect", refuse)
    options = jobs.user_options({})["userOptions"]
    # An empty userOptions would make Avogadro run the command immediately.
    assert options
    assert options["Status"]["type"] == "text"
    assert "expired" in options["Status"]["default"]


def test_the_selected_row_is_read_back_as_a_job_number(offline):
    row = jobs.DELIMITER.join(["1963207", "H2N", "Molecular Energy", "gaussian", "x"])
    result = jobs.run({"options": {"Job": row}})
    assert result["moleculeFormat"] == "qcjson"
    document = json.loads(result["qcjson"])
    assert document["schema_name"] == "QC_JSON"
    # Named on the way out; the energy is left for the reader to resolve.
    assert document["name"] == "H2N (1963207)"
    assert "total_energy" not in document["properties"]
    assert result["message"].endswith("-55.2 Hartree")
    # WebMO supplied connectivity, so Avogadro must not re-perceive bonds.
    assert "bond" not in result


def test_no_selection_leaves_the_molecule_alone(offline):
    assert jobs.run({"options": {"Job": ""}}) == {"message": "No job selected."}


def test_an_unfinished_job_is_reported_rather_than_imported(offline):
    row = jobs.DELIMITER.join(["1963200", "CH2O", "", "", ""])
    result = jobs.run({"options": {"Job": row}})
    assert "running" in result["warning"]
    assert "qcjson" not in result


def test_a_second_listing_asks_the_server_for_nothing(offline, monkeypatch):
    jobs.user_options({})

    asked = []
    original = offline.job

    def watched(number):
        asked.append(number)
        return original(number)

    monkeypatch.setattr(offline, "job", watched)
    table = jobs.user_options({})["userOptions"]["Job"]

    # 1963207 finished, so it is served from the cache; 1963200 is still
    # running and has to be asked about again.
    assert asked == [1963200]
    assert len(table["rows"]) == 2


def test_opening_a_job_reuses_the_metadata_the_picker_cached(offline, monkeypatch):
    jobs.user_options({})  # fills the cache

    asked = []
    original = offline.job
    monkeypatch.setattr(
        offline, "job", lambda number: (asked.append(number), original(number))[1]
    )

    row = jobs.DELIMITER.join(["1963207", "H2N", "", "", ""])
    assert "qcjson" in jobs.run({"options": {"Job": row}})
    assert asked == [], "a completed job was fetched again to open it"


def refusing(offline, monkeypatch, number, error):
    original = offline.job

    def job(asked):
        if asked == number:
            raise error
        return original(asked)

    monkeypatch.setattr(offline, "job", job)


def test_a_forbidden_job_is_skipped_and_the_rest_listed(offline, monkeypatch):
    refusing(offline, monkeypatch, 1963207, WebMOError("Not authorized."))
    table = jobs.user_options({})["userOptions"]["Job"]
    assert [row[0] for row in table["rows"]] == ["1963200"]


def test_an_expired_session_mid_list_is_reported(offline, monkeypatch):
    refusing(offline, monkeypatch, 1963200, WebMOAuthError("session expired"))
    options = jobs.user_options({})["userOptions"]
    assert list(options) == ["Status"]
    assert "expired" in options["Status"]["default"]


@pytest.mark.parametrize("job", ["junk", "1963207"])
def test_failures_are_reported_as_errors(offline, monkeypatch, job):
    def refuse(number):
        raise WebMOError("No such job")

    monkeypatch.setattr(offline, "results", refuse)
    assert list(jobs.run({"options": {"Job": job}})) == ["error"]


@pytest.mark.parametrize("results", [{}, {**RESULTS, "success": False}])
def test_useless_results_are_not_a_plain_message(offline, monkeypatch, results):
    monkeypatch.setattr(offline, "results", lambda number: dict(results))
    reply = jobs.run({"options": {"Job": "1963207"}})
    assert list(reply) == ["warning" if results else "error"]
