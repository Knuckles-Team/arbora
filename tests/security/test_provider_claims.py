"""What a provider's token says about a person's roles (ARBORA-IDENTITY-R056)."""

from __future__ import annotations

import pytest

from arbora.security.provider_claims import provider_roles, rule_claims

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R056")

TOKEN = {
    "iss": "https://idp.example/a b",
    "tenant_id": "acme, inc",
    "roles": ["staff"],
    "resource_access": {
        "web": {"roles": ["admin"]},
        "payroll": {"roles": ["root"]},
        "broken": "text",
    },
}


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ARBORA_ROLES_CLAIMS", "ARBORA_SIGN_IN_CLIENTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", "web")


def test_a_role_at_a_foreign_client_is_no_role_here() -> None:
    assert provider_roles(TOKEN) == ("staff", "admin")


def test_without_a_client_for_people_no_client_role_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("WEBUI_OIDC_CLIENT_ID")
    assert provider_roles(TOKEN) == ("staff",)


def test_the_operator_may_point_to_another_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_ROLES_CLAIMS", "/resource_access/payroll/roles")
    assert provider_roles(TOKEN) == ("root",)


def test_one_tenant_and_one_issuer_stay_one_value() -> None:
    stated = rule_claims(TOKEN)
    assert stated["tenant"] == ["acme, inc"]
    assert stated["iss"] == ["https://idp.example/a b"]
