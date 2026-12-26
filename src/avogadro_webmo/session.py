#  This source file is part of the Avogadro project
#  This source code is released under the BSD-3-Clause License, (see "LICENSE").

"""Turn stored configuration into a logged-in client."""

from . import config
from .client import WebMOAuthError, WebMOClient

NOT_CONFIGURED = (
    "No WebMO server configured.\nRun Extensions › WebMO › Server "
    "Settings… first."
)
EXPIRED = (
    "The WebMO session has expired.\nRun Extensions › WebMO › "
    "Server Settings… to sign in again."
)
REFUSED = (
    "WebMO refused the stored password.\nRun Extensions › WebMO › "
    "Server Settings… to sign in again."
)


def connect(cfg=None, deadline=None):
    """A client with a live token, renewing silently if one is stored.

    Raises WebMOAuthError with something the user can act on when there is no
    way to get a session without them typing a password again. No request the
    client makes, signing in included, runs past a deadline.
    """
    cfg = cfg or config.load_config()
    if not cfg.get("url") or not cfg.get("username"):
        raise WebMOAuthError(NOT_CONFIGURED)

    client = WebMOClient(cfg["url"], cfg["username"], config.load_token(cfg))
    client.deadline = deadline

    def sign_in():
        # If the password went into the keychain we can renew without
        # bothering the user.
        password = config.load_password(cfg)
        if not password:
            raise WebMOAuthError(EXPIRED)
        hours = int(cfg.get("session_hours", 24))
        try:
            client.login(password, hours)
        except WebMOAuthError:
            raise WebMOAuthError(REFUSED) from None
        config.save_token(cfg, client.token, hours)

    if client.token:
        # The server may have dropped it before its expiry date.
        client.renew = sign_in
    else:
        sign_in()
    return client
