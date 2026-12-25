"""The forms in which providers write a right (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

import pytest

from arbora.security.token_rights import (
    effective_scopes,
    names_only_pages,
    unknown_rights,
)
from tests.security.test_people import Engine, _claims, _name

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.3")

HELD = ("kg:read", "kv:shared:write", "mcp:delegate", "mcp:discover")


def _left(*scopes: str, roles: tuple[str, ...] = ()) -> tuple[str, ...]:
    return effective_scopes(HELD, scopes, trusted=True, roles=roles)


@pytest.mark.parametrize(
    "scopes",
    [
        pytest.param((), id="none"),
        pytest.param(("openid", "profile", "email", "offline_access"), id="standard"),
        pytest.param(("address", "phone", "groups", "device_sso"), id="okta"),
        pytest.param(
            ("acr", "basic", "roles", "web-origins", "microprofile-jwt", "mcp-fleet"),
            id="keycloak client scopes",
        ),
        pytest.param(("access",), id="entra, as docs/identity.md sets it up"),
        pytest.param(("access_as_user",), id="entra"),
        pytest.param(("api://1f2e/access", "api://1f2e/.default"), id="with its path"),
        pytest.param(
            ("openid", "https://www.googleapis.com/auth/userinfo.email"), id="google"
        ),
        pytest.param(("webui:admin", "WEBUI:USER"), id="pages"),
    ],
)
def test_the_names_of_a_sign_in_limit_nobody(scopes: tuple[str, ...]) -> None:
    assert _left(*scopes) == HELD
    assert unknown_rights(scopes) == ()


@pytest.mark.parametrize(
    "scope",
    [
        "mcp:discover",
        "MCP:DISCOVER",
        "Mcp.Discover",
        "mcp.discover",
        "arbora.mcp.discover",
        "api://arbora/mcp:discover",
        "https://arbora.invalid:8443/mcp.discover",
        "urn:arbora:mcp:discover",
    ],
)
def test_a_right_counts_in_every_form(scope: str) -> None:
    assert _left("openid", scope) == ("mcp:discover",)


def test_a_right_of_three_parts_is_read_whole() -> None:
    assert _left("urn:arbora:kv:shared:write") == ("kv:shared:write",)


@pytest.mark.parametrize(
    "scope",
    [
        "payments.read",
        "read:reports",
        "mcp:nope",
        "api://arbora/read",
        "urn:arbora:nothing",
        "mcp.kg.admin",
    ],
)
def test_a_scope_that_arbora_does_not_know_limits(scope: str) -> None:
    assert _left("openid", scope) == ()
    assert unknown_rights(["openid", scope]) == (scope,)
    assert _left(scope, "kg:read") == ("kg:read",)


def test_a_team_with_a_dot_in_its_name_limits_nobody() -> None:
    teams = ("fleet.operators", "Sales.EMEA", "/staff/kg.team", "reports:viewer")
    assert _left("openid", roles=teams) == HELD
    assert _left("openid", roles=("Mcp.Discover",)) == ("mcp:discover",)
    assert _left("openid", roles=("MCP:DELEGAT",)) == ()


def test_only_pages() -> None:
    assert names_only_pages(["openid"], ["webui:admin"])
    assert not names_only_pages(["mcp.discover"], ["webui:admin"])


def test_an_unknown_scope_is_named_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    claims = _claims(scope="openid payments.read")
    person = _name(Engine(), claims, "openid", "payments.read", "fleet.operators")
    assert not {"kg:read", "kv:write", "work:write"} & set(person.roles)
    assert "'payments.read'" in caplog.text and "fleet.operators" not in caplog.text
