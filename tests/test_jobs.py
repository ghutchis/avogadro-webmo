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
    deadline = None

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
        "2026-09-01 18:27",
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
    assert set(result) == {"moleculeFormat", "qcjson"}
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


def test_job_numbers_are_padded_to_sort_as_numbers(offline, monkeypatch):
    offline.numbers = [1963207, 999]
    monkeypatch.setitem(METADATA, 999, {**METADATA[1963207], "jobNumber": 999})
    rows = jobs.user_options({})["userOptions"]["Job"]["rows"]
    assert [row[0] for row in rows] == ["1963207", "    999"]


@pytest.mark.parametrize("text", ["", "yesterday", "2026-09-01"])
def test_an_unfamiliar_date_is_left_alone(text):
    assert jobs._date(text) == text


def test_unfinished_jobs_bring_a_status_column(offline, monkeypatch):
    cfg = {**jobs.config.load_config(), "only_completed": False}
    monkeypatch.setattr(jobs.config, "load_config", lambda: cfg)
    table = jobs.user_options({})["userOptions"]["Job"]
    assert table["headers"] == jobs.HEADERS + ["Status"]
    assert [row[-1] for row in table["rows"]] == ["complete", "running"]
    assert all(len(row) == len(table["headers"]) for row in table["rows"])


def test_the_number_field_is_there_even_with_no_jobs(offline):
    offline.numbers = []
    options = jobs.user_options({})["userOptions"]
    assert list(options) == ["Job number", "Status"]
    assert options["Job number"]["save"] is False


def test_a_typed_number_wins_over_the_picked_row(offline):
    row = jobs.DELIMITER.join(["1963200", "CH2O", "", "", ""])
    result = jobs.run({"options": {"Job": row, "Job number": " 1963207 "}})
    assert json.loads(result["qcjson"])["name"] == "H2N (1963207)"


def test_a_typed_number_must_be_digits(offline):
    assert list(jobs.run({"options": {"Job number": "12a"}})) == ["error"]


def test_ok_on_the_error_form_does_nothing(offline):
    assert jobs.run({"options": {}}) == {}


def test_the_status_line_names_the_account_and_host(offline, monkeypatch):
    cfg = {**jobs.config.load_config(), "url": "https://host.example/x/rest.cgi"}
    monkeypatch.setattr(jobs.config, "load_config", lambda: cfg)
    status = jobs.user_options({})["userOptions"]["Status"]["default"]
    assert status == "2 of 2 recent jobs · guest @ host.example"


def test_the_molecule_is_named_after_its_job():
    metadata = {"jobName": "CH2O", "jobNumber": 1963200}
    assert jobs._molecule_name(metadata) == "CH2O (1963200)"
    assert jobs._molecule_name({"jobName": "CH2O"}) == "CH2O"
    assert jobs._molecule_name({"jobNumber": 1}) == ""
