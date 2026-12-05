"""The sandbox instance profile runs the city with no production data (ARBORA-DEPLOY-R022)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from arbora.api.domain.deployment import genesis_environments as genesis
from arbora.deployment.sandbox_fleet import load_sandbox_profile

SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "deploy"
    / "environments"
    / "samples"
    / "sandbox.yaml"
)


def _raw() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(SAMPLE.read_text(encoding="utf-8"))
    return document


def _load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: dict[str, Any]):
    directory = tmp_path / "environments"
    directory.mkdir(exist_ok=True)
    (directory / "sandbox.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    monkeypatch.setattr(genesis, "_extension_dir", lambda: directory)
    return genesis.load_environment_profile("sandbox")


@pytest.mark.spec("ARBORA-DEPLOY-R022")
def test_profile_refuses_auth_none_production_references_and_live_connectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _load(tmp_path, monkeypatch, _raw()).sandbox is not None

    none_mode = copy.deepcopy(_raw())
    none_mode["sandbox"]["auth_mode"] = "none"
    with pytest.raises(genesis.SandboxProfileRefusal) as refused:
        _load(tmp_path, monkeypatch, none_mode)
    assert refused.value.code == "SANDBOX_AUTH_MODE_NONE_REFUSED"

    production = copy.deepcopy(_raw())
    production["secrets"]["required"][1]["ref"] = "vault://apps/arbora/langfuse-otel"
    with pytest.raises(genesis.SandboxProfileRefusal) as refused:
        _load(tmp_path, monkeypatch, production)
    assert refused.value.code == "SANDBOX_PRODUCTION_REFERENCE"
    assert "secrets.required[langfuse-otel].ref" in str(refused.value)

    for ref in ("k8s-secret://platform/arbora-secrets", "env://ENGINE_HMAC_KEY"):
        other = copy.deepcopy(_raw())
        other["secrets"]["required"][0]["ref"] = ref
        with pytest.raises(genesis.SandboxProfileRefusal) as refused:
            _load(tmp_path, monkeypatch, other)
        assert refused.value.code == "SANDBOX_PRODUCTION_REFERENCE"
        assert "secrets.required[arbora-secrets].ref" in str(refused.value)

    for field, value in (("serving_mode", "live"), ("fixture_mode", False)):
        live = copy.deepcopy(_raw())
        live["sandbox"]["connectors"][3][field] = value
        name = live["sandbox"]["connectors"][3]["name"]
        with pytest.raises(genesis.SandboxProfileRefusal) as refused:
            _load(tmp_path, monkeypatch, live)
        assert refused.value.code == "SANDBOX_CONNECTOR_NOT_FIXTURE"
        assert name in str(refused.value)


@pytest.mark.spec("ARBORA-DEPLOY-R022")
@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda s: s.update(namespace="other"), id="foreign-namespace"),
        pytest.param(lambda s: s.update(store="restored"), id="store-not-fresh"),
        pytest.param(lambda s: s.update(restore="backup"), id="restores-a-backup"),
        pytest.param(lambda s: s.update(ingress_gate="open"), id="ingress-not-gated"),
        pytest.param(lambda s: s["user"].update(roles=["admin"]), id="admin-role"),
        pytest.param(
            lambda s: s["user"]["scopes"].append("kg:admin"), id="admin-scope"
        ),
        pytest.param(
            lambda s: s["user"].update(scopes=["kg:read"]), id="no-city-scope"
        ),
        pytest.param(
            lambda s: s["connectors"][0].update(address="http://x"), id="address"
        ),
        pytest.param(lambda s: s.update(extra="x"), id="unrecognized-key"),
    ],
)
def test_the_closed_section_refuses_each_other_departure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutate: Any
) -> None:
    raw = copy.deepcopy(_raw())
    mutate(raw["sandbox"])
    with pytest.raises(genesis.EnvironmentProfileError):
        _load(tmp_path, monkeypatch, raw)


@pytest.mark.spec("ARBORA-DEPLOY-R022")
def test_rendered_plan_has_own_namespace_fresh_store_fixtures_and_gated_ingress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _load(tmp_path, monkeypatch, _raw())
    plan = genesis.sandbox_plan(profile)

    assert plan["namespace"] == profile.target.namespace == "sandbox-city"
    assert plan["store"] == {"mode": "fresh", "restore": None}
    # The fleet is the fixture fleet of the sandbox profile, every connector in fixture mode.
    assert {c["connector"] for c in plan["fleet"]} == load_sandbox_profile().connectors
    assert all(
        c["serving_mode"] == "fixture" and c["fixture_mode"] for c in plan["fleet"]
    )
    assert plan["user"]["roles"] == [] and "fleet:read" in plan["user"]["scopes"]
    assert plan["ingress"]["gate"] == "identity"
    assert plan["ingress"]["auth_mode"] != "none"
    # References only: no value, no production store, endpoint or credential.
    text = json.dumps(plan)
    assert "fuseki" not in text and "vault://" not in text
    # A profile without the section has no sandbox plan.
    with pytest.raises(genesis.EnvironmentProfileError):
        genesis.sandbox_plan(genesis.load_environment_profile("test"))


@pytest.mark.spec("ARBORA-DEPLOY-R022")
def test_the_shipped_profiles_are_unchanged_and_the_sample_stays_out_of_the_builtin_set() -> (
    None
):
    assert genesis.load_environment_profile("prod").sandbox is None
    assert "sandbox" not in genesis.list_environment_profiles()
    assert SAMPLE.is_file()
