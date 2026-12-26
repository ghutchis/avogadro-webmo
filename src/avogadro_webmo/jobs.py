#  This source file is part of the Avogadro project
#  This source code is released under the BSD-3-Clause License, (see "LICENSE").

"""The "open" feature: pick a job from a table, import it as QC_JSON."""

import json
import logging
import time
import urllib.parse
from datetime import datetime

from . import cache, config
from .client import WebMOAuthError, WebMOError, WebMOTimeout
from .session import connect

logger = logging.getLogger(__name__)

# Cells are joined with this, and the selected row comes back the same way.
DELIMITER = "\t"

HEADERS = ["Job", "Name", "Calculation", "Engine", "Date"]

# --user-options is killed at 30 s. Everything the listing asks of the server
# has to fit well inside that, showing a short list rather than being killed
# and showing an empty dialog.
FETCH_BUDGET_SECONDS = 20.0


def user_options(_avo_input=None):
    """Built fresh on every activation, which is the point of "dynamic"."""
    deadline = time.monotonic() + FETCH_BUDGET_SECONDS
    try:
        headers, rows, status = _list_jobs(deadline)
    except WebMOError as error:
        return {"userOptions": _status_only(str(error))}
    except Exception:  # a bug here must not leave an empty dialog
        logger.exception("Building the job list failed")
        return {"userOptions": _status_only("Could not build the job list.")}

    options = {}
    if rows:
        options["Job"] = {
            "type": "table",
            "order": 1,
            "selectable": True,
            "sortable": True,
            "delimiter": DELIMITER,
            "headers": headers,
            "rows": rows,
            "toolTip": "Pick a job, then press OK to load it.",
        }
    options["Job number"] = {
        "type": "string",
        "order": 2,
        "default": "",
        "placeholderText": "Or type a job number",
        "toolTip": "Loads this job, listed or not, instead of the one picked.",
        # Avogadro would otherwise restore the number next time, and it would
        # override the row picked.
        "save": False,
    }
    options["Status"] = {"type": "text", "order": 3, "default": status}
    return {"userOptions": options}


def run(avo_input):
    options = avo_input.get("options", {})
    if "Job" not in options and "Job number" not in options:
        return {}  # OK on the form which only explained what went wrong

    selected = (options.get("Job number") or "").strip()
    if not selected:
        selected = (options.get("Job") or "").strip()
    if not selected:
        return {"message": "No job selected."}

    number = selected.split(DELIMITER, 1)[0].strip()
    if not number.isdigit():
        return {"error": f"Could not read a job number from {selected!r}."}

    try:
        cfg = config.load_config()
        client = connect(cfg)
        # The picker listed this job moments ago, so a finished one is already
        # on disk; only a job still running has to be asked about again.
        metadata = cache.JobCache.load(cfg).get(number) or client.job(number)
        status = str(metadata.get("jobStatus", "")).lower()
        if status and status != "complete":
            return {
                "warning": (
                    f"Job {number} is {status}, so it has no results to read."
                    + (
                        f"\nFailure code {metadata['failureCode']}."
                        if metadata.get("failureCode")
                        else ""
                    )
                )
            }
        results = client.results(number)
    except WebMOError as error:
        return {"error": str(error)}

    if not results.get("symbols") or not results.get("geometry"):
        return {"error": f"Job {number} returned no structure."}
    if results.get("success") is False:
        return {"warning": f"WebMO reports job {number} did not succeed."}

    name = _molecule_name(metadata)
    if name:
        results["name"] = name  # the reader prefers this over "comment"

    # Hand over the raw document: qcschema.cpp treats schema_name "QC_JSON" as
    # the WebMO variant, so nothing is converted here. No "bond" key: WebMO
    # supplies connectivity, and asking Avogadro to re-perceive would throw the
    # engine's own bonding away.
    return {"moleculeFormat": "qcjson", "qcjson": json.dumps(results)}


def _molecule_name(metadata):
    """A name tying the molecule back to its job."""
    name = metadata.get("jobName") or ""
    number = metadata.get("jobNumber")
    if name and number is not None:
        return f"{name} ({number})"
    return name


def fetch_jobs(client, cfg, progress=None):
    """Metadata for the recent jobs, from the cache where possible.

    Returns (number, metadata) pairs, how many jobs were asked for, and whether
    the client's deadline cut the list short.
    """
    filters = {}
    if cfg["only_completed"]:
        filters["status"] = "complete"

    numbers = client.jobs(**filters)
    numbers = numbers[: int(cfg["job_count"])]

    memo = cache.JobCache.load(cfg)
    found = []
    truncated = False
    for done, number in enumerate(numbers):
        if progress:
            progress(done, len(numbers))
        metadata = memo.get(number)
        if metadata is None:
            # Only a request has to beat the clock; cache hits are free, so
            # they are still listed once time is up.
            if client.deadline is not None and time.monotonic() >= client.deadline:
                truncated = True
                continue
            try:
                metadata = client.job(number)
            except WebMOAuthError:
                raise  # no job will load, so say why instead of skipping all
            except WebMOTimeout:
                truncated = True
                continue
            except WebMOError as error:
                logger.warning("Skipping job %s: %s", number, error)
                continue
            memo.put(number, metadata)
        found.append((number, metadata))
    return found, len(numbers), truncated


def _list_jobs(deadline):
    """Headers and rows for the table, plus a line describing them."""
    cfg = config.load_config()
    client = connect(cfg, deadline)
    found, total, truncated = fetch_jobs(client, cfg)

    # The status only varies when unfinished jobs are listed too.
    with_status = not cfg["only_completed"]
    headers = HEADERS + ["Status"] if with_status else HEADERS

    rows = []
    for number, metadata in found:
        row = _row(number, metadata)
        if with_status:
            row.append(str(metadata.get("jobStatus", "")))
        rows.append(row)

    # Avogadro sorts cells as text, so pad the numbers to sort as numbers.
    width = max((len(row[0]) for row in rows), default=0)
    for row in rows:
        row[0] = row[0].rjust(width)

    where = f"{cfg['username']} @ {urllib.parse.urlsplit(cfg['url']).netloc}"
    status = f"{len(rows)} of {total} recent jobs · {where}"
    if truncated:
        status += (
            f"\nStopped after {FETCH_BUDGET_SECONDS:.0f} s; reopen to list the rest."
        )
    return headers, rows, status


def _date(text):
    """Cells sort as text, so put the year first. Anything else is left be."""
    try:
        when = datetime.strptime(text, "%m/%d/%Y %H:%M")
    except ValueError:
        return text
    return when.strftime("%Y-%m-%d %H:%M")


def _row(number, metadata):
    return [
        str(number),
        str(metadata.get("jobName", "")),
        str(metadata.get("jobDescription", "")),
        str(metadata.get("jobEngine", "")),
        _date(str(metadata.get("jobDate", ""))),
    ]


def _status_only(message):
    """A form with nothing but an explanation.

    Returning no options at all would make Avogadro treat the command as
    having none and run it immediately, so there is always something here.
    """
    return {"Status": {"type": "text", "order": 1, "default": message}}
