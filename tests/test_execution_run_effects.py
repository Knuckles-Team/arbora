"""ARBORA-PTE-R005: the effect boundary inside programs.

T-011: a program calling a destructive-effect item refuses by item name with
no effect; a write-effect item lands under the direct-call rules -- the same
item-annotation classification and the same capacity partition as ``fleet.call``
-- and a program cannot manufacture a plan confirmation for its internal calls.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.error_budget import Partition
from arbora.api.invoke.pipeline import invoke
from arbora.api.invoke.plan import PlanLease, PlanState
from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.api.registry import Effect, Surface
from arbora.core.claims import params_digest
from arbora.security.operation_result import OpError
from tests._execution_support import (
    FakeGateway,
    FakeOutcomeRecorder,
    FakePartitionLimiter,
    FakeTool,
    approved,
    execution_context,
)

pytestmark = pytest.mark.spec("ARBORA-PTE-R005")

_OP = composed_execution.operations()[0]


async def test_destructive_item_refuses_inside_program() -> None:
    gateway = FakeGateway(
        {
            ("srv", "read_a"): FakeTool(effect=Effect.READ, result={"ok": True}),
            ("srv", "delete_c"): FakeTool(effect=Effect.DESTRUCTIVE),
        }
    )
    context = execution_context(gateway=gateway)
    program = (
        "a = await call_tool('srv/read_a', {})\n"
        "try:\n"
        "    await call_tool('srv/delete_c', {})\n"
        "except Exception as exc:\n"
        "    return {\n"
        "        'read': a,\n"
        "        'code': getattr(exc, 'code', None),\n"
        "        'detail': getattr(exc, 'detail', None),\n"
        "    }\n"
    )
    params = ProgramRunParams(
        program=program, tool_names=["srv/read_a", "srv/delete_c"]
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    value = outcome["value"]
    # The typed refusal names the item; the read still composed.
    assert value["result"]["code"] == "POLICY_DENIED"
    assert value["result"]["detail"]["server"] == "srv"
    assert value["result"]["detail"]["tool"] == "delete_c"
    assert value["result"]["read"] == {"ok": True}
    # No effect: the destructive item was never called.
    assert [(server, tool) for server, tool, _, _ in gateway.calls] == [
        ("srv", "read_a")
    ]
    records = value["tool_calls"]
    assert records[1]["status"] == "error"
    assert records[1]["error"] == ""
    assert records[1]["error_character_count"] > 0
    assert records[1]["error_digest"]


async def test_write_item_lands_under_the_direct_call_rules() -> None:
    limiter = FakePartitionLimiter()
    recorder = FakeOutcomeRecorder()
    gateway = FakeGateway(
        {("srv", "write_b"): FakeTool(effect=Effect.WRITE, result={"written": True})}
    )
    context = execution_context(
        gateway=gateway,
        audit_services=None,
        partition_limiter=limiter,
        outcome_recorder=recorder,
    )
    program = "return await call_tool('srv/write_b', {'text': 'hi'})"
    params = ProgramRunParams(
        program=program,
        tool_names=["srv/write_b"],
        approved_writes=approved(("srv", "write_b", {"text": "hi"})),
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    assert outcome["value"]["result"] == {"written": True}
    # The call carried the caller's identity and the write classification.
    _, _, arguments, kwargs = gateway.calls[0]
    assert arguments == {"text": "hi"}
    assert kwargs["expected_effect"] is Effect.WRITE
    # The capacity partition is the direct-call one: tenant/child/class/revision.
    assert limiter.partitions == [
        Partition(
            tenant="tenant-a",
            child="srv",
            operation_class="write",
            policy_revision="rev-1",
        )
    ]
    assert recorder.recorded
    # A program cannot manufacture a plan confirmation: the bridge carries a
    # tool name and arguments, never an approval reference: the fleet.call
    # chokepoint forwards the call with no approval (an empty reference).
    assert kwargs["approval_ref"] == ""


async def test_a_throttled_call_refuses_without_an_effect() -> None:
    limiter = FakePartitionLimiter(throttle=True)
    recorder = FakeOutcomeRecorder()
    gateway = FakeGateway(
        {("srv", "write_b"): FakeTool(effect=Effect.WRITE, result={"written": True})}
    )
    context = execution_context(
        gateway=gateway,
        partition_limiter=limiter,
        outcome_recorder=recorder,
    )
    program = (
        "try:\n"
        "    await call_tool('srv/write_b', {})\n"
        "except Exception as exc:\n"
        "    return getattr(exc, 'code', None)\n"
        "return 'unreachable'\n"
    )
    params = ProgramRunParams(
        program=program,
        tool_names=["srv/write_b"],
        approved_writes=approved(("srv", "write_b", {})),
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    assert outcome["value"]["result"] == "CAPACITY_THROTTLED"
    assert gateway.calls == []
    assert recorder.recorded == []


class _StrictPlans:
    """A plan store that consumes a plan only for the exact binding it issued."""

    def __init__(self) -> None:
        self.issued: dict[str, Any] = {}
        self._count = 0

    async def issue(self, binding: Any, params: Any = None, gate: Any = None) -> str:
        self._count += 1
        reference = f"plan:{self._count}"
        self.issued[reference] = binding
        return reference

    async def validate(self, plan_ref: str, binding: Any) -> Any:
        return None, None

    async def consume(
        self, plan_ref: str, binding: Any, **_confirmation: Any
    ) -> OpError | None:
        held = self.issued.pop(plan_ref, None)
        return None if held == binding else OpError("PLAN_MISMATCH")

    async def lease(self, plan_ref: str, tenant: str) -> PlanLease | None:
        return (
            None if plan_ref in self.issued else PlanLease(plan_ref, PlanState.CONSUMED)
        )


def _door_pipeline(context: Any) -> Any:
    """The real invoke pipeline serving ``execution.run`` as well as ``fleet.call``."""
    inner = context.operation_services
    nested = inner.runtime.dispatch

    leases: list[Any] = []
    context.leases_seen = leases

    async def dispatch(op: Any, params: Any, request: Any) -> Any:
        if op.id == "execution.run":
            leases.append(request.plan_lease)
            return await handle_execution_run(context, params, op)
        return await nested(op, params, request)

    plans = _StrictPlans()
    services = replace(
        inner,
        runtime=SimpleNamespace(**{**vars(inner.runtime), "dispatch": dispatch}),
        plans=plans,
        external_effect_operations=frozenset({"fleet.call", "execution.run"}),
    )
    context.operation_services = services
    return services


_WRITER = (
    "n = (await call_tool('srv/read_a', {}))['n']\n"
    "codes = []\n"
    "for i in range(n):\n"
    "    try:\n"
    "        await call_tool('srv/write_b', {'i': i})\n"
    "        codes.append('ok')\n"
    "    except Exception as exc:\n"
    "        codes.append(exc.code)\n"
    "return codes\n"
)


async def test_writes_run_only_from_the_approved_preview_list() -> None:
    reads = FakeTool(effect=Effect.READ, result={"n": 2})
    gateway = FakeGateway(
        {
            ("srv", "read_a"): reads,
            ("srv", "write_b"): FakeTool(effect=Effect.WRITE, result={"ok": True}),
        }
    )
    context = execution_context(gateway=gateway)
    services = _door_pipeline(context)
    caller = context.caller
    params = {"program": _WRITER, "tool_names": ["srv/read_a", "srv/write_b"]}

    def writes_made() -> list[Any]:
        return [args for _, tool, args, _ in gateway.calls if tool == "write_b"]

    # The dry run executes the read, performs no write, and lists both.
    dry = await invoke(
        "execution.run",
        params,
        caller,
        Surface.MCP,
        services=services,
        idempotency_key="dry-1",
    )
    assert dry.code == "CONFIRMATION_REQUIRED"
    assert dry.details["writes"] == [
        {"server": "srv", "tool": "write_b", "args_digest": params_digest({"i": 0})},
        {"server": "srv", "tool": "write_b", "args_digest": params_digest({"i": 1})},
    ]
    assert writes_made() == []
    assert len(gateway.calls) == 1

    # One confirmation of that plan performs exactly the listed writes.
    confirmed = await invoke(
        "execution.run",
        dry.details["params"],
        caller,
        Surface.MCP,
        services=services,
        plan_ref=dry.details["plan_ref"],
        idempotency_key="confirm-1",
    )
    assert confirmed.code == "OK"
    assert confirmed.value["value"]["result"] == ["ok", "ok"]
    # The pipeline handed the consumed lease of that plan to the handler's context.
    # (the preview ran with no plan, so it held no lease).
    assert context.leases_seen == [
        None,
        PlanLease(dry.details["plan_ref"], PlanState.CONSUMED),
    ]
    assert writes_made() == [{"i": 0}, {"i": 1}]

    # The approved list cannot be manufactured: without a plan it only
    # answers a confirmation, and a consumed plan never runs twice.
    unplanned = await invoke(
        "execution.run",
        dry.details["params"],
        caller,
        Surface.MCP,
        services=services,
        idempotency_key="confirm-2",
    )
    assert unplanned.code == "CONFIRMATION_REQUIRED"
    replayed = await invoke(
        "execution.run",
        dry.details["params"],
        caller,
        Surface.MCP,
        services=services,
        plan_ref=dry.details["plan_ref"],
        idempotency_key="confirm-3",
    )
    assert replayed.code == "PLAN_MISMATCH"
    assert writes_made() == [{"i": 0}, {"i": 1}]

    # A confirmed run that reaches a write the dry run did not refuses it.
    reads.result = {"n": 3}
    again = await invoke(
        "execution.run",
        dry.details["params"],
        caller,
        Surface.MCP,
        services=services,
        plan_ref=unplanned.details["plan_ref"],
        idempotency_key="confirm-4",
    )
    assert again.code == "OK"
    assert again.value["value"]["result"] == ["ok", "ok", "POLICY_DENIED"]
    assert writes_made() == [{"i": 0}, {"i": 1}, {"i": 0}, {"i": 1}]
