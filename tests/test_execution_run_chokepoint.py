"""Every in-program call enters the fleet.call chokepoint as the caller (ARBORA-PTE-R003).

A program's call is dispatched as ``fleet.call`` through the one invoke
pipeline, so the item's resolved confirmation and principal rule apply exactly
as they do to a direct call: an admin item (console step-up, undelegated
human) or a human-only item called by a service never reaches the gateway, and
each call journals under its own idempotency key instead of replaying the
first call's answer.
"""

from __future__ import annotations

import pytest

from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.api.registry import Effect, PrincipalRule
from tests._execution_support import (
    FakeGateway,
    FakeTool,
    approved,
    execution_caller,
    execution_context,
)

pytestmark = pytest.mark.spec("ARBORA-PTE-R003")

_OP = composed_execution.operations()[0]

_PROBE = (
    "try:\n"
    "    await call_tool('srv/{tool}', {{}})\n"
    "except Exception as exc:\n"
    "    return getattr(exc, 'code', None)\n"
    "return 'called'\n"
)


async def _run(context: object, tool: str) -> object:
    # The confirmed run: the write is on its approved list (ARBORA-PTE-R005),
    # so only the chokepoint's own rules stand between it and the gateway.
    params = ProgramRunParams(
        program=_PROBE.format(tool=tool),
        tool_names=[f"srv/{tool}"],
        approved_writes=approved(("srv", tool, {})),
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    return outcome["value"]["result"]


async def test_an_admin_item_needs_the_console_step_up_a_program_cannot_give() -> None:
    gateway = FakeGateway({("srv", "rotate_keys"): FakeTool(effect=Effect.ADMIN)})
    context = execution_context(gateway=gateway)
    assert await _run(context, "rotate_keys") == "STEP_UP_REQUIRED"
    assert gateway.calls == []


async def test_a_human_only_item_refuses_a_service_caller() -> None:
    gateway = FakeGateway(
        {
            ("srv", "approve"): FakeTool(
                effect=Effect.WRITE, principals=PrincipalRule.HUMAN
            )
        }
    )
    context = execution_context(
        gateway=gateway, caller=execution_caller(principal_kind="service")
    )
    assert await _run(context, "approve") == "PRINCIPAL_NOT_ALLOWED"
    assert gateway.calls == []


async def test_each_inner_call_journals_under_its_own_key() -> None:
    gateway = FakeGateway({("srv", "append"): FakeTool(effect=Effect.WRITE)})
    context = execution_context(gateway=gateway)
    # Identical arguments twice: one shared key would replay the first answer.
    program = (
        "await call_tool('srv/append', {'n': 1})\n"
        "await call_tool('srv/append', {'n': 1})\n"
        "return 'done'\n"
    )
    params = ProgramRunParams(
        program=program,
        tool_names=["srv/append"],
        approved_writes=approved(
            ("srv", "append", {"n": 1}), ("srv", "append", {"n": 1})
        ),
    ).model_dump(mode="json")
    await handle_execution_run(context, params, _OP)
    assert [args for _, _, args, _ in gateway.calls] == [{"n": 1}, {"n": 1}]
    reserve = context.operation_services.effects.reserve
    identities = [call.args[0] for call in reserve.call_args_list]
    assert len(identities) == 2
    assert identities[0] != identities[1]
