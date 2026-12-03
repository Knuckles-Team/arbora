"""The sandbox instance profile (ARBORA-DEPLOY-R022)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from arbora.api.domain.deployment.sandbox_instance import (
    SandboxProfileRefused,
    rendered_plan,
    validate_sandbox_profile,
)
from arbora.deployment.sandbox_fleet import load_sandbox_profile

SAMPLE = (
    Path(__file__).resolve().parents[2] / "deploy/environments/samples/sandbox.yaml"
)
SITE = {
    "sandbox/namespace": "ns-sandbox",
    "sandbox/user": "sandbox-user",
    "sandbox/ingress_host": "city.sandbox.example.test",
}


def _sample() -> dict[str, Any]:
    return yaml.safe_load(SAMPLE.read_text(encoding="utf-8"))


def _refusal(mutate: Any) -> SandboxProfileRefused:
    profile = copy.deepcopy(_sample())
    mutate(profile)
    with pytest.raises(SandboxProfileRefused) as refused:
        validate_sandbox_profile(profile)
    return refused.value


@pytest.mark.spec("ARBORA-DEPLOY-R022")
def test_profile_refuses_auth_none_production_references_and_live_connectors() -> None:
    validate_sandbox_profile(_sample())
    none = _refusal(lambda p: p["identity"].update(auth_mode="none"))
    assert none.code == "SANDBOX_AUTH_MODE_NONE_REFUSED"

    live = _refusal(lambda p: p["fleet"].update(fixture_mode=False))
    assert live.code == "SANDBOX_CONNECTOR_NOT_FIXTURE"
    with pytest.raises(SandboxProfileRefused) as rendered:
        rendered_plan(_sample(), SITE, {"fixture-arcade": "arcade", "live-erp": "erp"})
    assert rendered.value.code == "SANDBOX_CONNECTOR_NOT_FIXTURE"
    assert "live-erp" in str(rendered.value)

    cases = {
        "secrets.user_credential_ref": lambda p: p["secrets"].update(
            user_credential_ref="vault://prod/user"
        ),
        "secrets.tls_secret_ref": lambda p: p["secrets"].update(
            tls_secret_ref="k8s-secret://prod/tls"
        ),
        "namespace": lambda p: p.update(namespace="production"),
        "ingress.host": lambda p: p["ingress"].update(host="city.example.com"),
        "store": lambda p: p["store"].update(restore_backup=True),
    }
    for field, mutate in cases.items():
        refused = _refusal(mutate)
        assert refused.code == "SANDBOX_PRODUCTION_REFERENCE", field
        assert refused.field == field

    admin = _refusal(lambda p: p["user"].update(scopes=["fleet:read", "admin"]))
    assert admin.code == "SANDBOX_USER_SCOPE_REFUSED"


@pytest.mark.spec("ARBORA-DEPLOY-R022")
def test_rendered_plan_has_own_namespace_fresh_store_fixtures_and_gated_ingress() -> (
    None
):
    fleet = {e.server: e.profile for e in load_sandbox_profile().entries}
    plan = rendered_plan(_sample(), SITE, fleet)
    assert plan["namespace"] == "ns-sandbox"
    assert plan["store"] == {"empty_at_deploy": True, "restore_backup": False}
    assert [c["server"] for c in plan["connectors"]] == sorted(fleet)
    assert all(c["fixture_mode"] is True for c in plan["connectors"])
    assert plan["user"] == {
        "principal": "sandbox-user",
        "scopes": ["fleet:control", "fleet:read"],
    }
    assert plan["identity"]["auth_mode"] != "none"
    assert plan["ingress"] == {
        "host": "city.sandbox.example.test",
        "gated_by": "identity",
    }
    assert all(
        v.startswith(("vault://sandbox/", "k8s-secret://site/sandbox-"))
        for v in plan["secrets"].values()
    )
    with pytest.raises(SandboxProfileRefused):
        rendered_plan(_sample(), {"sandbox/namespace": "x"}, fleet)
