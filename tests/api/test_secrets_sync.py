"""``secrets.sync`` seeds only the missing secrets, composed from two declared capabilities (ARBORA-FLEET-R129)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import secrets_sync
from arbora.api.registry import Confirm, Effect, Idempotency, PrincipalRule
from tests.api import _secret_store_declared as store

pytestmark = pytest.mark.spec("ARBORA-FLEET-R129")

SENTINEL = "s3cr3t-value-that-must-never-leave"


class _Store:
    """The secret store as the connector's tools answer it, recorded: a get of an absent path
    is the connector's own ``API error: 404`` text; a put stores the value."""

    def __init__(self, held: dict[str, str], *, fail_reads: bool = False) -> None:
        self.held = dict(held)
        self.writes: list[str] = []
        self.fail_reads = fail_reads

    async def call(
        self,
        _context: Any,
        capability: str,
        arguments: dict[str, Any],
        *,
        read_only: bool,
    ):
        assert read_only is (capability == "secrets.get")
        binding = next(c for c in store.CAPABILITIES if c["id"] == capability)
        # the call must fit the tool the connector serves, by the declaration's own mapping
        mapped = {
            binding.get("arguments", {}).get(k, k): v for k, v in arguments.items()
        }
        assert binding["tool"] in store.SERVED
        assert {k.split(".")[0] for k in mapped} <= set(
            store.SERVED[binding["tool"]]["params"]
        )
        path = arguments["key"]
        if capability == "secrets.get":
            if self.fail_reads:
                return None, {"error": "API error: 503: sealed"}
            if path in self.held:
                return None, {"data": {"data": {"value": self.held[path]}}}
            return None, {"error": "API error: 404: secret not found"}
        self.held[path] = arguments["value"]
        self.writes.append(path)
        return None, {"data": {"version": 1}}


@pytest.mark.asyncio
async def test_a_stored_key_is_kept_and_only_a_missing_key_is_written(monkeypatch):
    fake = _Store({"web/KEPT": "already"})
    monkeypatch.setattr(secrets_sync, "call_capability", fake.call)
    result = await secrets_sync.handle_secrets_sync(
        SimpleNamespace(),
        {
            "service": "web",
            "env_keys": ["KEPT", "NEW", "ABSENT"],
            "values": {"KEPT": "replacement", "NEW": SENTINEL},
        },
        None,
    )
    assert result["present"] == ["KEPT"] and result["written"] == ["NEW"]
    assert result["missing"] == ["ABSENT"]
    assert fake.writes == ["web/NEW"] and fake.held["web/KEPT"] == "already"
    assert result["refs"]["NEW"] == "vault://web/NEW"


@pytest.mark.asyncio
async def test_no_secret_value_appears_in_any_result_or_refusal(monkeypatch):
    fake = _Store({"web/KEPT": SENTINEL})
    monkeypatch.setattr(secrets_sync, "call_capability", fake.call)
    result = await secrets_sync.handle_secrets_sync(
        SimpleNamespace(),
        {
            "service": "web",
            "env_keys": ["KEPT", "NEW"],
            "values": {"NEW": SENTINEL + "2"},
        },
        None,
    )
    assert SENTINEL not in json.dumps(result)
    refusing = _Store({}, fail_reads=True)
    monkeypatch.setattr(secrets_sync, "call_capability", refusing.call)
    with pytest.raises(OperationRefused) as refused:
        await secrets_sync.handle_secrets_sync(
            SimpleNamespace(),
            {"service": "web", "env_keys": ["A"], "values": {"A": SENTINEL}},
            None,
        )
    assert SENTINEL not in repr(refused.value.__dict__) + str(refused.value)
    assert SENTINEL not in repr(
        secrets_sync.SecretsSyncParams(
            service="web", env_keys=["A"], values={"A": SENTINEL}
        )
    )


@pytest.mark.asyncio
async def test_a_store_failure_writes_nothing_more(monkeypatch):
    fake = _Store({}, fail_reads=True)
    monkeypatch.setattr(secrets_sync, "call_capability", fake.call)
    with pytest.raises(OperationRefused) as refused:
        await secrets_sync.handle_secrets_sync(
            SimpleNamespace(),
            {"service": "web", "env_keys": ["A", "B"], "values": {"A": "x", "B": "y"}},
            None,
        )
    assert refused.value.code == "UNAVAILABLE" and fake.writes == []


@pytest.mark.asyncio
async def test_a_rerun_after_a_partial_write_finds_the_written_keys_present(
    monkeypatch,
):
    fake = _Store({})
    monkeypatch.setattr(secrets_sync, "call_capability", fake.call)
    params = {"service": "web", "env_keys": ["A", "B"], "values": {"A": "x", "B": "y"}}
    first = await secrets_sync.handle_secrets_sync(SimpleNamespace(), params, None)
    again = await secrets_sync.handle_secrets_sync(SimpleNamespace(), params, None)
    assert first["written"] == ["A", "B"]
    assert again["written"] == [] and again["present"] == ["A", "B"]


@pytest.mark.asyncio
async def test_with_no_provider_the_operation_refuses_typed():
    from arbora.fleet.declarations import Declarations

    context = SimpleNamespace(services={"fleet_declarations": Declarations()})
    with pytest.raises(OperationRefused) as refused:
        await secrets_sync.handle_secrets_sync(
            context, {"service": "web", "env_keys": ["A"], "values": {}}, None
        )
    assert refused.value.code == "CAPABILITY_UNAVAILABLE"


def test_the_operation_is_a_previewed_keyed_audited_write_for_an_undelegated_human():
    (op,) = secrets_sync.operations()
    assert op.effect == Effect.WRITE and op.confirm == Confirm.PLAN
    assert op.idempotency == Idempotency.KEY_REQUIRED
    assert op.principals == PrincipalRule.HUMAN_UNDELEGATED


def test_the_params_refuse_a_value_for_a_key_that_is_not_listed_and_duplicate_keys():
    with pytest.raises(ValueError):
        secrets_sync.SecretsSyncParams(service="web", env_keys=["A"], values={"B": "x"})
    with pytest.raises(ValueError):
        secrets_sync.SecretsSyncParams(service="web", env_keys=["A", "A"])


def test_the_declared_provider_binds_both_credential_capabilities():
    from arbora.core.capability_binding import CapabilityBinder

    binder = CapabilityBinder(store.declarations())
    assert binder.bind("secrets.get").tool == "openbao_kv2_get"
    assert binder.bind("secrets.set").tool == "openbao_kv2_put"
