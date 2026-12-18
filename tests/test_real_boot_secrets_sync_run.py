"""``secrets.sync``: the lease read and the stored run record, against a real engine.

The booted stack of ``tests/test_real_boot.py`` gives a real ``medulla-server``. A plan lease
is issued and consumed through ``EgPlanStore`` over the engine's control leases, the handler
reads that lease from the engine and runs, the run record is stored in the engine-backed effect
journal, and ``secrets.sync_run`` reads it back, also through a second journal instance. Only
the secret store is a double: no vault runs here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.mcp_server.effect_journal import EgEffectJournal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import EgPlanStore, PlanBinding, PlanState
from arbora.api.ops import secrets_sync
from arbora.mcp_server.served_invocation import (
    PLAN_LEASE_KIND,
    PoolLeases,
    _LeaseClient,
)
from tests import test_real_boot as boot
from tests.api import _secret_store_declared as store

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-FLEET-R129.1"),
    pytest.mark.timeout(boot.HEAVY_BOOT_TEST_TIMEOUT_S),
]

stack = boot.stack
_OP = next(op for op in secrets_sync.operations() if op.id == secrets_sync.OP_ID)


def _claims() -> dict[str, Any]:
    return {
        "principal": boot.PROCESS_SUBJECT,
        "tenant": boot.TENANT,
        "audience": boot.AUDIENCE,
        "agent_id": boot.PROCESS_SUBJECT,
        "roles": list(boot.ROLES),
        "scopes": list(boot.ROLES),
        "policy_version": boot.POLICY_VERSION,
        "delegation": [],
    }


async def _client(stack: dict[str, Any]) -> Any:
    from medulla import MedullaClient

    return await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name="__control__",
        verified_context=_claims(),
    )


def _binding(tag: str) -> PlanBinding:
    return PlanBinding(
        op_id=secrets_sync.OP_ID,
        params_digest=tag,
        principal=boot.PROCESS_SUBJECT,
        tenant=boot.TENANT,
        policy_revision=boot.POLICY_VERSION,
        registry_digest="real-engine-test",
        effect="write",
        confirm="plan",
    )


async def _journal(stack: dict[str, Any]) -> EgEffectJournal:
    client = await _client(stack)
    return EgEffectJournal(lambda: _awaited(client), claims=_claims)


async def _awaited(value: Any) -> Any:
    return value


@pytest.fixture
async def plans(stack: dict[str, Any]) -> AsyncIterator[EgPlanStore]:
    client = await _client(stack)
    yield EgPlanStore(
        _LeaseClient(PoolLeases(lambda: _awaited(client))), lease_kind=PLAN_LEASE_KIND
    )
    await client.close()


def _context(plans: EgPlanStore, lease: Any, journal: Any) -> Any:
    return SimpleNamespace(
        plan_lease=lease,
        caller=SimpleNamespace(tenant=boot.TENANT),
        operation_services=SimpleNamespace(effects=journal),
    )


async def _consumed_lease(plans: EgPlanStore, tag: str) -> tuple[str, PlanBinding, Any]:
    binding = _binding(tag)
    ref = await plans.issue(binding, {})
    issued = await plans.lease(ref, boot.TENANT)
    assert issued is not None and issued.state is PlanState.ISSUED
    assert await plans.consume(ref, binding) is None
    consumed = await plans.lease(ref, boot.TENANT)
    assert consumed is not None and consumed.state is PlanState.CONSUMED
    assert consumed.id == ref
    return ref, binding, consumed


async def test_the_engine_lease_is_read_as_issued_then_consumed_and_gates_the_run(
    stack: dict[str, Any], plans: EgPlanStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    binding = _binding("lease-1")
    ref = await plans.issue(binding, {})
    issued = await plans.lease(ref, boot.TENANT)
    assert issued is not None and issued.state is PlanState.ISSUED
    assert await plans.lease("arbora_plan:absent", boot.TENANT) is None

    # A lease the engine holds as issued is not consumed: the run is refused, nothing is read.
    fake = store.FakeStore({"web/KEPT": "x"})
    monkeypatch.setattr(secrets_sync, "call_capability", fake.call)
    params = {"service": "web", "env_keys": ["KEPT", "NEW"], "values": {"NEW": "v"}}
    with pytest.raises(OperationRefused) as early:
        await secrets_sync.handle_secrets_sync(
            _context(plans, issued, None), params, _OP
        )
    assert early.value.code == "PLAN_NOT_CONSUMED" and fake.reads == []

    assert await plans.consume(ref, binding) is None
    consumed = await plans.lease(ref, boot.TENANT)
    assert consumed is not None and consumed.state is PlanState.CONSUMED
    assert consumed.id == ref
    # A consumed lease is spent: it cannot be consumed again.
    again = await plans.consume(ref, binding)
    assert again is not None and again.code == "PLAN_CONSUMED"


async def test_a_run_is_stored_in_the_engine_and_read_back_by_run_id(
    stack: dict[str, Any], plans: EgPlanStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref, _binding_, consumed = await _consumed_lease(plans, "run-1")
    fake = store.FakeStore({"web/KEPT": "x"})
    monkeypatch.setattr(secrets_sync, "call_capability", fake.call)
    journal = await _journal(stack)
    params = {"service": "web", "env_keys": ["KEPT", "NEW"], "values": {"NEW": "v"}}
    result = await secrets_sync.handle_secrets_sync(
        _context(plans, consumed, journal), params, _OP
    )
    assert result["run_id"] == ref and result["state"] == "done"
    assert result["written"] == ["NEW"] and result["present"] == ["KEPT"]

    # Read back by run id, through a second journal instance over the same engine.
    reader = await _journal(stack)
    record = await secrets_sync.handle_secrets_sync_run(
        _context(plans, None, reader), {"run_id": ref}, _OP
    )
    assert record == {
        "run_id": ref,
        "service": "web",
        "state": "done",
        "lease": {"id": ref, "state": "consumed"},
        "keys": {"KEPT": "present", "NEW": "written"},
    }
    assert "v" not in str(record.values())
    with pytest.raises(OperationRefused) as unknown:
        await secrets_sync.handle_secrets_sync_run(
            _context(plans, None, reader), {"run_id": "arbora_plan:none"}, _OP
        )
    assert unknown.value.code == "NOT_FOUND"
