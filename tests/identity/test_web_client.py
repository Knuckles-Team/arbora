"""The settings of the browser sign-in at a provider (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.environment import read_env
from arbora.identity.sign_in_checks import SignInMisconfigured
from arbora.identity.web_client import web_sign_in

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.3")

NAMES = (
    "WEBUI_OIDC_CLIENT_ID",
    "WEBUI_OIDC_CLIENT_SECRET",
    "WEBUI_OIDC_ISSUER",
    "WEBUI_OIDC_REDIRECT_URI",
    "WEBUI_SESSION_KEY",
)


@pytest.fixture(name="settings")
def _settings(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in NAMES:
        # Set first, so that what the call itself adds is taken back after the test.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return monkeypatch


def _config(**changes: Any) -> Any:
    held = {
        "enable_web_ui": True,
        "webui_auth_mode": "required",
        "webui_origin": "https://arbora.example/",
        "auth_jwt_issuer": "https://provider.example/realms/one",
    }
    return SimpleNamespace(**{**held, **changes})


def _sign_in(**changes: Any) -> bool:
    return web_sign_in(_config(**changes), key=lambda: "made-key")


# spec: ARBORA-IDENTITY-R009.3
def test_client_secret_and_address_are_enough(settings: pytest.MonkeyPatch) -> None:
    settings.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    settings.setenv("WEBUI_OIDC_CLIENT_SECRET", "minted")
    assert _sign_in() is True
    assert read_env("WEBUI_OIDC_ISSUER") == "https://provider.example/realms/one"
    assert read_env("WEBUI_OIDC_REDIRECT_URI") == "https://arbora.example/auth/callback"
    assert read_env("WEBUI_SESSION_KEY") == "made-key"


# spec: ARBORA-IDENTITY-R009.3
def test_what_the_operator_sets_stays(settings: pytest.MonkeyPatch) -> None:
    given = {name: f"https://given.example/{name}" for name in NAMES}
    for name, value in given.items():
        settings.setenv(name, value)
    assert _sign_in(auth_jwt_issuer=given["WEBUI_OIDC_ISSUER"]) is True
    assert given == {name: read_env(name) for name in NAMES}


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.parametrize(
    ("client", "secret", "changes", "said"),
    [
        ("web", "", {}, "WEBUI_OIDC_CLIENT_SECRET is missing"),
        ("", "minted", {}, "WEBUI_OIDC_CLIENT_ID is missing"),
        ("", "", {"webui_auth_mode": "oidc"}, "WEBUI_OIDC_CLIENT_ID is missing"),
        ("web", "minted", {"webui_origin": ""}, "WEBUI_ORIGIN must be the address"),
        ("web", "minted", {"webui_auth_mode": "eg"}, "is not offered in this version"),
    ],
)
def test_a_half_configured_sign_in_refuses_the_start(
    settings: pytest.MonkeyPatch,
    client: str,
    secret: str,
    changes: dict[str, Any],
    said: str,
) -> None:
    settings.setenv("WEBUI_OIDC_CLIENT_ID", client)
    settings.setenv("WEBUI_OIDC_CLIENT_SECRET", secret)
    with pytest.raises(SignInMisconfigured, match=said):
        _sign_in(**changes)


# spec: ARBORA-IDENTITY-R009.3
def test_two_providers_for_people_refuse_the_start(
    settings: pytest.MonkeyPatch,
) -> None:
    settings.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    settings.setenv("WEBUI_OIDC_CLIENT_SECRET", "minted")
    settings.setenv("WEBUI_OIDC_ISSUER", "https://provider.example/realms/two")
    with pytest.raises(SignInMisconfigured, match="WEBUI_OIDC_ISSUER and AUTH_JWT_"):
        _sign_in()


# spec: ARBORA-IDENTITY-R009.3
def test_nothing_is_asked_where_no_browser_signs_in(
    settings: pytest.MonkeyPatch,
) -> None:
    assert not _sign_in()
    assert not _sign_in(webui_auth_mode="none")
    assert not _sign_in(enable_web_ui=False)
    assert not any(read_env(name) for name in NAMES)
