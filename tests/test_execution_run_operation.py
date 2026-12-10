"""ARBORA-PTE-R001: the composed execution operation registers, lists, answers.

T-001: the operation module is in the factory tuple; the operation registers,
is listed by discovery for its scope and by no one else, and one composed run
returns the composed value, logs, per-call records and run identifiers. The
served surfaces are the registry's own projections of this one declaration:
MCP ``act`` and HTTP ``POST /api/v1/execution/run`` ride the same invoke
pipeline as every other served operation.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.composed_execution import (
    ProgramRunParams,
    ProgramRunResult,
    handle_execution_run,
    operations,
)
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    HttpShape,
    Idempotency,
    Registry,
    Surface,
    Verb,
)
from tests._execution_support import FakeGateway, FakeTool, execution_context

pytestmark = pytest.mark.spec("ARBORA-PTE-R001")

_OP = operations()[0]


@dataclass(frozen=True)
class _FakeCaller:
    """A concrete stand-in structurally satisfying the registry ``Caller``."""

    effective_scopes: frozenset[str]
    principal_kind: str = "human"
    delegated: bool = False


def _allow_all(_op: object, _caller: object) -> bool:
    return True


def test_execution_run_is_declared_for_both_surfaces_and_not_yet_served() -> None:
    # The served registry carries no execution.run until the code step's
    # network boundary ships (ARBORA-PTE-R006).
    assert get_registry().get("execution.run") is None
    registry = Registry((*get_registry(), *operations()))
    op = registry.get("execution.run")
    assert op is not None
    assert op.verb is Verb.ACT
    assert op.effect is Effect.WRITE
    assert op.audit is AuditClass.EVENT
    assert op.scopes == frozenset({"mcp:delegate"})
    assert op.http == HttpShape(method="POST", path="/api/v1/execution/run")
    assert op.idempotency is Idempotency.KEY_REQUIRED
    assert op.params is ProgramRunParams
    assert op.result is ProgramRunResult
    assert isinstance(op.binding, Composite)
    assert op.binding.handler == (
        "arbora.api.ops.composed_execution.handle_execution_run"
    )
    # Both served surfaces project this one declaration.
    assert Surface.MCP in op.surfaces
    assert Surface.HTTP in op.surfaces
    # Discovery lists the operation only for a caller holding its scope.
    listed = registry.find(_FakeCaller(frozenset({"mcp:delegate"})), policy=_allow_all)
    assert any(item.id == "execution.run" for item in listed)
    denied = registry.find(_FakeCaller(frozenset()), policy=_allow_all)
    assert not any(item.id == "execution.run" for item in denied)


async def test_composed_run_returns_the_result_shape() -> None:
    gateway = FakeGateway(
        {
            ("srv", "read_a"): FakeTool(effect=Effect.READ, result={"a": 1}),
            ("srv", "read_b"): FakeTool(effect=Effect.READ, result={"b": 2}),
        }
    )
    context = execution_context(gateway=gateway)
    program = (
        "a = await call_tool('srv/read_a', {})\n"
        "b = await tools['srv/read_b'].call({})\n"
        "print('composed')\n"
        "return {'a': a, 'b': b}\n"
    )
    params = ProgramRunParams(
        program=program, tool_names=["srv/read_a", "srv/read_b"]
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    value = outcome["value"]
    assert value["result"] == {"a": {"a": 1}, "b": {"b": 2}}
    assert value["logs"] == ["composed"]
    assert len(value["tool_calls"]) == 2
    assert value["run_id"].startswith("run:")
    assert value["trace_id"].startswith("trace:")
    assert value["registry_digest"] == context.registry_digest
    assert [(server, tool) for server, tool, _, _ in gateway.calls] == [
        ("srv", "read_a"),
        ("srv", "read_b"),
    ]


async def test_a_failing_program_is_a_typed_refusal_not_a_silent_success() -> None:
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(
        program="raise ValueError('program failed')", tool_names=["srv/read_a"]
    ).model_dump(mode="json")
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "INVALID_ARGUMENT"
    assert refusal.value.details["error_type"] == "ValueError"
    assert refusal.value.details["run_id"].startswith("run:")
