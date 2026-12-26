#  This source file is part of the Avogadro project
#  This source code is released under the BSD-3-Clause License, (see "LICENSE").

"""The "settings" feature: point at a server, sign in, remember the token.

The form itself is a static JSON file, customization/settings_options.json.
It can be, because Avogadro persists what the user typed into a command dialog
and restores it next time -- and deliberately never persists a password field,
so the one value that must not be remembered is not.
"""

import json
import logging
import os
import urllib.parse
from functools import partial

from . import cache, config, jobs
from .client import WebMOAuthError, WebMOClient, WebMOError, normalize_url
from .session import connect

logger = logging.getLogger(__name__)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
HTTP_WARNING = (
    "This server uses http, so your password and jobs travel unencrypted. "
    "Use https if the server supports it."
)


def run(avo_input):
    options = avo_input.get("options", {})
    cfg = config.load_config()

    previous = dict(cfg)
    try:
        url = normalize_url(options.get("Server URL", ""))
    except WebMOError as error:
        return {"error": str(error)}

    username = (options.get("Username") or "").strip()
    password = options.get("Password") or ""
    hours = int(options.get("Session length (hours)") or cfg["session_hours"])

    if not username:
        return {"error": "A WebMO user name is required."}

    cfg.update(
        url=url,
        username=username,
        session_hours=hours,
        job_count=int(options.get("Jobs to list") or cfg["job_count"]),
        only_completed=bool(options.get("Only completed jobs", cfg["only_completed"])),
    )

    # /status needs no token, so it separates "wrong URL" from "wrong password"
    # long before the login attempt can confuse the two.
    client = WebMOClient(url, username)
    try:
        status = client.status()
    except WebMOError as error:
        return {"error": f"Could not reach that server.\n{error}"}
    cfg["server_version"] = status.get("version", "")

    if not password:
        # Let the user correct a URL or user name without retyping the
        # password, as long as a session is already stored for them.
        if previous.get("url") == url and previous.get("username") == username:
            config.save_config(cfg)
            try:
                _fill_cache(connect(cfg), cfg)
            except WebMOAuthError:
                return {
                    "warning": "Settings saved, but there is no current session. "
                    "Enter your password to sign in again."
                }
            except WebMOError as error:
                logger.warning("Could not list recent jobs: %s", error)
            return {
                "message": f"Settings saved.\n{username} @ {url}\n"
                f"WebMO {cfg['server_version']}."
            }
        return {"error": "A password is required to sign in to WebMO."}

    try:
        client.login(password, hours)
    except WebMOError as error:
        return {"error": f"WebMO refused the sign-in.\n{error}"}

    old = (previous.get("url"), previous.get("username"))
    if all(old) and old != (url, username):
        # The new account works, so the old one's secrets and cached listings
        # can go. Before save_token: forget() removes the token file.
        config.forget(previous)
        cache.forget(previous)

    config.save_config(cfg)
    in_keychain = config.save_token(cfg, client.token, hours)
    config.save_password(cfg, password)

    # Only now that everything is saved: Cancel kills the process.
    try:
        _fill_cache(client, cfg)
    except Exception:  # signed in all the same
        logger.warning("Could not list recent jobs", exc_info=True)

    message = (
        f"Connected to WebMO {cfg['server_version']} as {username}.\n"
        f"The session lasts {hours} hour(s)."
    )
    if not in_keychain:
        message += (
            "\n\nNo system keychain was available, so the token was written to "
            f"{config.token_fallback_path()} (readable only by you). The "
            "password was not stored."
        )
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme == "http" and parsed.hostname not in LOCAL_HOSTS:
        # One box, not a message and then a warning.
        return {"warning": f"{message}\n\n{HTTP_WARNING}"}
    return {"message": message}


def _fill_cache(client, cfg):
    """Fetch the recent jobs now, where there is no deadline, so that Open Job
    finds them cached."""
    progress = partial(report_progress, "Listing recent jobs…")
    jobs.fetch_jobs(client, cfg, progress=progress)


def report_progress(message, value, maximum):
    """One line of Avogadro's progress protocol."""
    # Older Avogadro cannot parse these lines, so wait to be asked for them.
    if not os.environ.get("AVO_PROGRESS_PROTOCOL"):
        return
    payload = {"message": message, "value": value, "maximum": maximum}
    print(json.dumps({"avogadro": payload}), flush=True)
