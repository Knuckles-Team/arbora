"""The forms in which providers write a right (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

import pytest

from arbora.security.token_rights import (
    effective_scopes,
    names_only_pages,
    resembling_rights,
    role_names,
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
        "mcp_discover",
        "mcp-discover",
        "mcp%3Adiscover",
        "mcp\uff1adiscover",
        "arbora.mcp.discover",
        "api://arbora/mcp:discover",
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
        # A right behind a name that is not arbora's is somebody else's.
        "mcp.kg.read",
        "not:kg:read",
        "deny.mcp.delegate",
        "api://other/kg:read",
        "https://arbora.invalid:8443/kg.read",
        "urn:other:kg:read",
        "kg:read:kg:write",
        # What only opens arbora says more behind a right.
        "kg:read/access",
        "kg:read/.default",
        "api://arbora/kg:read/access",
        "kg:nope/access",
        "kg:re\u0131d",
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


@pytest.mark.parametrize(
    ("role", "left"),
    [
        ("KG:READ", ("kg:read",)),
        ("kg.read", ("kg:read",)),
        ("api://arbora/kg:read", ("kg:read",)),
        ("urn:arbora:kg:read", ("kg:read",)),
        ("api://other/kg:read", ()),
        ("urn:other:kg:read", ()),
        ("kg:nope", ()),
        ("kg-read", HELD),
        ("https://groups.example.invalid/team", HELD),
    ],
)
def test_a_role_in_the_form_of_an_address(role: str, left: tuple[str, ...]) -> None:
    assert _left("openid", roles=(role,)) == left
    # What speaks of rights is never shown as a plain role.
    assert role_names([role]) == ((role,) if left == HELD else ())


def test_a_word_that_resembles_a_right_is_named_and_limits_nobody(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert _left("openid", "mcpdiscover") == HELD
    assert resembling_rights(["openid", "read", "mcpdiscover"]) == ("mcpdiscover",)
    assert resembling_rights(["mcp:discover", "mcp-fleet", "agent-services"]) == ()
    _name(Engine(), _claims(scope="openid kgread"), "openid", "kgread")
    assert "'kgread'" in caplog.text


def test_only_pages() -> None:
    assert names_only_pages(["openid"], ["webui:admin"])
    assert not names_only_pages(["mcp.discover"], ["webui:admin"])


def test_an_unknown_scope_is_named_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    claims = _claims(scope="openid payments.read")
    person = _name(Engine(), claims, "openid", "payments.read", "fleet.operators")
    assert not {"kg:read", "kv:write", "work:write"} & set(person.roles)
    assert "'payments.read'" in caplog.text and "fleet.operators" not in caplog.text
