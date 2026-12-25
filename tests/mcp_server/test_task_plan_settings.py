"""Operator configuration is explicit, strict and validated before launch."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.core.settings import ArboraConfig, RuntimeConfig
from arbora.mcp_server.host_context import build_host_context
from arbora.mcp_server.task_plan import configured_task_plan
from arbora.security.key_cache import JwksCache

pytestmark = pytest.mark.spec("ARBORA-HOST-R001.2.1.2")
CONFIG = {
    "policy": {"policy": "default"},
    "max_concurrency": 2,
    "max_steps": 4,
}


def test_default_disabled(monkeypatch):
    monkeypatch.delenv("ARBORA_TASK_PLAN", raising=False)
    assert configured_task_plan(RuntimeConfig()) is None


def test_config_model_accepts_missing_static_schema_pin():
    config = ArboraConfig(ARBORA_TASK_PLAN=json.dumps(CONFIG))
    assert config.task_plan is not None
    assert "feature_schema" not in config.task_plan


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2")
def test_config_json_setting_reaches_trusted_composition(monkeypatch):
    from arbora.mcp_server import served_invocation

    monkeypatch.setenv("ARBORA_TASK_PLAN", json.dumps(CONFIG))
    config = RuntimeConfig()
    config.graph_service_endpoints = ["unix:///fixture"]
    compose = Mock(return_value=object())
    monkeypatch.setattr(served_invocation, "compose_served_invocation", compose)
    served_invocation.served_invocation_from_settings(
        config=config,
        keys=JwksCache(RuntimeConfig()),
        process_session=lambda: SimpleNamespace(graph="fixture"),
        engine_pool=lambda: object(),
        action_policies=ActionPolicies(),
        bindings={},
        fleet_effect=None,
    )
    trusted = compose.call_args.kwargs["task_plan_config"]
    assert trusted.max_steps == 4
    assert trusted.feature_schema == {}


@pytest.mark.spec("ARBORA-OPS-R901")
def test_a_plan_can_be_sealed_without_a_setting(monkeypatch):
    """Else no operation that a person confirms gets a plan on a plain installation."""
    from arbora.mcp_server.served_invocation import _plan_seal_key

    monkeypatch.delenv("ARBORA_PLAN_SEAL_KEY_HEX", raising=False)
    made = _plan_seal_key()
    assert len(made) == 32 and made != _plan_seal_key()
    monkeypatch.setenv("ARBORA_PLAN_SEAL_KEY_HEX", "ab" * 32)
    assert _plan_seal_key() == b"\xab" * 32


@pytest.mark.spec("ARBORA-OPS-R901")
@pytest.mark.parametrize("malformed", ["no key", "ab" * 31])
def test_a_malformed_seal_key_stops_the_start(monkeypatch, malformed):
    from arbora.mcp_server.served_invocation import _plan_seal_key

    monkeypatch.setenv("ARBORA_PLAN_SEAL_KEY_HEX", malformed)
    with pytest.raises(ValueError, match="64 hexadecimal digits") as refused:
        _plan_seal_key()
    assert malformed not in str(refused.value)


@pytest.mark.spec("ARBORA-OPS-R901")
def test_several_processes_need_one_shared_key(monkeypatch):
    from arbora.mcp_server.served_invocation import _plan_seal_key

    monkeypatch.setenv("ARBORA_REPLICAS", "2")
    monkeypatch.delenv("ARBORA_PLAN_SEAL_KEY_HEX", raising=False)
    with pytest.raises(ValueError, match="every arbora process needs the same"):
        _plan_seal_key()
    monkeypatch.setenv("ARBORA_PLAN_SEAL_KEY_HEX", "ab" * 32)
    assert _plan_seal_key() == b"\xab" * 32


@pytest.mark.parametrize(
    "change",
    [
        {"max_steps": True},
        {"max_concurrency": 0},
        {"timeout_seconds": "10"},
        {"timeout_seconds": float("inf")},
        {"tenant": "injected"},
        {"model": "injected"},
        {"client": "injected"},
        {"policy": []},
        {"plan_scaffold": "on"},
    ],
)
def test_malformed_settings_fail_closed(monkeypatch, change):
    monkeypatch.setenv("ARBORA_TASK_PLAN", json.dumps({**CONFIG, **change}))
    with pytest.raises((TypeError, ValueError)):
        configured_task_plan(RuntimeConfig())
    with pytest.raises((TypeError, ValueError)):
        ArboraConfig(ARBORA_TASK_PLAN=json.dumps({**CONFIG, **change}))


@pytest.mark.spec("ARBORA-CAPACITY-R752.5")
def test_a_plan_runs_no_more_steps_at_once_than_its_model_has_places(monkeypatch):
    def model(places):
        capacity = {
            "group": "g",
            "initial": places,
            "min": 1,
            "ceiling": places,
            "cell_ceiling": places,
            "group_slots": places,
        }
        entry = {"id": "m", "base_url": "http://x/v1", "capacity": capacity}
        monkeypatch.setenv("CHAT_MODELS", json.dumps([entry]))

    monkeypatch.setenv(
        "ARBORA_TASK_PLAN", json.dumps({**CONFIG, "max_steps": 8, "max_concurrency": 6})
    )
    model(16)
    planned = configured_task_plan(RuntimeConfig())
    assert planned is not None and planned.max_concurrency == 6
    model(4)
    with pytest.raises(ValueError, match="the model m has 4 places"):
        configured_task_plan(RuntimeConfig())


@pytest.mark.parametrize("raw", ["not-json", "[]", '{"max_steps":'])
def test_bad_json_never_silently_disables_feature(monkeypatch, raw):
    monkeypatch.setenv("ARBORA_TASK_PLAN", raw)
    with pytest.raises(ValueError):
        configured_task_plan(RuntimeConfig())


def test_content_digest_pin_refuses_before_process_authority(monkeypatch):
    from medulla.decision_client import TASK_PLAN_FEATURE_SCHEMA

    from arbora.mcp_server import server

    monkeypatch.setenv(
        "ARBORA_TASK_PLAN",
        json.dumps(
            {
                **CONFIG,
                "feature_schema": {
                    "component_id": "arbora.agents.plan_run.feature_schema",
                    "definition_digest": TASK_PLAN_FEATURE_SCHEMA["content_digest"],
                    "kind": "feature_schema",
                },
            }
        ),
    )
    mint = Mock(side_effect=AssertionError("must not mint"))
    monkeypatch.setattr(server.runtime, "_mint_process_session", mint)
    with pytest.raises(ValueError, match="content digest"):
        server._served_invocation(host=build_host_context())
    mint.assert_not_called()
