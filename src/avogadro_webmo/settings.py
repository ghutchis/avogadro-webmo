#  This source file is part of the Avogadro project
#  This source code is released under the BSD-3-Clause License, (see "LICENSE").

"""The "settings" feature: point at a server, sign in, remember the token.

The form itself is a static JSON file, customization/settings_options.json.
It can be, because Avogadro persists what the user typed into a command dialog
and restores it next time -- and deliberately never persists a password field,
so the one value that must not be remembered is not.
"""

import urllib.parse

from . import cache, config
from .client import WebMOClient, WebMOError, normalize_url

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
            return {"message": _describe(cfg)}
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


def _describe(cfg):
    if not cfg.get("url"):
        return "Not configured yet."
    signed_in = config.load_token(cfg) is not None
    state = "signed in" if signed_in else "no current session"
    version = cfg.get("server_version") or "unknown version"
    return f"{cfg['username']} @ {cfg['url']}\nWebMO {version}, {state}."
