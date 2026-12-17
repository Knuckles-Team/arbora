"""Governance records are written by the process identity (ARBORA-OPS-R918.10).

The engine lets only its System identity write an approval receipt, a confirmation, a
re-authentication, a spent mark, a playbook run or an approval rule
(MEDULLA-IDENTITY-R760.8). The host therefore writes them on the service client after its
own role check, and a person changes a rule only through ``approvals.rules.set`` and
``approvals.rules.remove``. The engine is a double at the client boundary.
"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.invoke.approval_rules import rule_node_id
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import approval_rule_admin as admin
from arbora.api.ops.registry_factory import get_registry
from tests.api._lane_double import EngineDouble, context


class Runtime:
    """``BoundOperationRuntime.as_service``: hands out the process identity's client."""

    def __init__(self, client: EngineDouble) -> None:
        self.client = client
        self.scopes: list[frozenset[str]] = []

    @contextlib.asynccontextmanager
    async def as_service(self, tenant: str, *, required_scopes: frozenset[str]):  # type: ignore[no-untyped-def]
        self.scopes.append(required_scopes)
        yield self.client


def stack(
    monkeypatch: pytest.MonkeyPatch, roles: tuple[str, ...], current: list[str]
) -> tuple[Any, EngineDouble, EngineDouble]:
    stored = {
        "type": "ApprovalRule",
        "approvalRequiredRole": current[0] if current else None,
    }
    read = lambda p: [[i, stored if current else None] for i in p["node_ids"]]  # noqa: E731
    caller_client = EngineDouble(GetNodePropertiesBatch=read)
    process_client = EngineDouble(
        AddNode=True,
        RemoveNode=True,
        CreateNodeIfAbsent=True,
    )
    ctx = context(caller_client, monkeypatch, tenant="t1")
    ctx.caller = SimpleNamespace(
        tenant="t1", principal="human:ann", roles=roles, engine_claims={}
    )
    ctx.service_identity = False
    ctx.operation_services = SimpleNamespace(runtime=Runtime(process_client))
    return ctx, caller_client, process_client


SET = {
    "action_kind": "restart.service",
    "required_role": "ops",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 3_600_000,
}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_an_operator_sets_a_rule_and_the_write_is_the_process_identitys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, caller_client, process_client = stack(monkeypatch, ("operator",), [])
    out = await admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    assert out["value"]["rule"]["approvalRequiredRole"] == "ops"
    methods = sorted(sent[0] for sent in process_client.sent)
    assert methods == ["AddNode", "CreateNodeIfAbsent"]
    written = {
        s[1]["node_id"]: msgpack.unpackb(s[1]["properties_msgpack"], raw=False)
        for s in process_client.sent
        if s[0] in {"AddNode", "CreateNodeIfAbsent"}
    }
    assert written[rule_node_id("t1", "restart.service")]["type"] == "ApprovalRule"
    # Nothing was written on the person's own client.
    assert not [
        s for s in caller_client.sent if s[0] in {"AddNode", "CreateNodeIfAbsent"}
    ]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_person_without_the_role_cannot_change_a_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("viewer",), ["ops"])
    for handler, params in (
        (admin.handle_rule_set, SET),
        (admin.handle_rule_remove, {"action_kind": "restart.service"}),
    ):
        with pytest.raises(OperationRefused) as refused:
            await handler(ctx, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "POLICY_DENIED"
    assert not [s for s in process_client.sent if s[0] in {"AddNode", "RemoveNode"}]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_holder_of_the_rules_own_role_may_remove_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("ops",), ["ops"])
    await admin.handle_rule_remove(ctx, {"action_kind": "restart.service"}, None)  # type: ignore[arg-type]
    removed = [s[1]["node_id"] for s in process_client.sent if s[0] == "RemoveNode"]
    assert removed == [rule_node_id("t1", "restart.service")]


@pytest.mark.spec("ARBORA-OPS-R918.10")
def test_the_rule_operations_are_registered_human_undelegated() -> None:
    registry = get_registry()
    for op_id in ("approvals.rules.set", "approvals.rules.remove"):
        op = registry.get(op_id)
        assert op is not None
        assert op.principals.name == "HUMAN_UNDELEGATED"
