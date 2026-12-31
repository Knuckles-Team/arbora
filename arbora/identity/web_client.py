"""How people sign in with the browser: at the identity provider (ARBORA-IDENTITY-R009.3).

An operator gives the client for people, its secret and the address that people open. The
address to come back to, the provider and the key of the sign-in cookie follow from what the
installation has already. Each can still be given, for an installation that needs another.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from arbora.core.environment import default_env, read_env

from .own_keys import SESSION_KEY_PATH, make_own_keys, own_key_store, session_key
from .sign_in_checks import SignInMisconfigured

__all__ = ["CALLBACK", "people_issuer", "redirect_address", "web_client", "web_sign_in"]

CALLBACK = "/auth/callback"
_CLIENT = "WEBUI_OIDC_CLIENT_ID"
_SECRET = "WEBUI_OIDC_CLIENT_SECRET"  # sanitizer:ignore - environment-variable name constant, not a credential value
_REDIRECT = "WEBUI_OIDC_REDIRECT_URI"
_SESSION_KEY = "WEBUI_SESSION_KEY"
_ISSUER = "WEBUI_OIDC_ISSUER"
_CLOSED_MODE = (
    "WEBUI_AUTH_MODE=eg is not offered in this version. Remove the setting and give "
    f"{_CLIENT}, {_SECRET} and WEBUI_ORIGIN: people then sign in at the identity provider."
)


def _text(name: str) -> str:
    return str(read_env(name) or "").strip()


def web_client() -> str:
    """The provider's client for people; empty when none is configured."""
    return _text(_CLIENT)


def people_issuer(accepted: str) -> str:
    """The issuer where people sign in: the one whose tokens arbora accepts.

    Two issuers would let an account of one count as an account of the other.

    Raises:
        SignInMisconfigured: the setting for the browser names another issuer.
    """
    given = _text(_ISSUER)
    if given and given != accepted:
        raise SignInMisconfigured(
            f"{_ISSUER} and AUTH_JWT_ISSUER name two providers. Remove {_ISSUER}, or give "
            "both exactly the same text, with or without a slash at the end."
        )
    return accepted


def redirect_address(config: Any) -> str:
    """The address at which the provider sends people back.

    Raises:
        SignInMisconfigured: no address is known that people open.
    """
    if given := _text(_REDIRECT):
        return given
    origin = str(config.webui_origin or "").strip().rstrip("/")
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.path:
        raise SignInMisconfigured(
            "WEBUI_ORIGIN must be the address that people open, for example "
            "https://arbora.example."
        )
    return origin + CALLBACK


def _session_key() -> str:
    make_own_keys((SESSION_KEY_PATH,))
    return session_key(own_key_store())


def web_sign_in(config: Any, key: Callable[[], str] = _session_key) -> bool:
    """Complete the settings of the browser sign-in; ``False`` where there is none.

    Raises:
        SignInMisconfigured: a setting is missing or names a way that is not offered.
        OwnKeyUnavailable: the key of the sign-in cookie was lost.
    """
    if not config.enable_web_ui or config.webui_auth_mode == "none":
        return False
    if config.webui_auth_mode == "eg":
        raise SignInMisconfigured(_CLOSED_MODE)
    if not web_client():
        if config.webui_auth_mode == "oidc" or _text(_SECRET):
            raise SignInMisconfigured(f"{_CLIENT} is missing: the client for people.")
        return False
    if not _text(_SECRET):
        raise SignInMisconfigured(f"{_SECRET} is missing: the secret of {_CLIENT}.")
    address = redirect_address(config)
    default_env(_ISSUER, people_issuer(str(config.auth_jwt_issuer or "")))
    default_env(_REDIRECT, address)
    if not _text(_SESSION_KEY):
        default_env(_SESSION_KEY, key())
    return True
