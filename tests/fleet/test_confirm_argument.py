"""A ``confirm`` argument of the caller approves nothing (ARBORA-FLEET-R077.1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.plan_confirmation import confirmed_plan_call
from arbora.api.errors import FleetRefusal
from arbora.api.registry import Confirm, Effect
from arbora.fleet.gateway_ops import (
    AdmittedTool,
    ConfirmingTools,
    FleetGateway,
    declares_confirm,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R077.1")

CALLER = SimpleNamespace(
    effective_scopes=frozenset({"mcp:delegate"}),
    session=object(),
    direct=True,
    principal="alice",
)
#: What the connector says about its tool.
SAYS = {
    "destructive": {"destructiveHint": True},
    "unhinted": None,
    "write": {"destructiveHint": False},
    "read": {"readOnlyHint": True, "destructiveHint": False},
}


class _Fleet:
    """A gateway over one tool, and what its connector received."""

    def __init__(self, hints: Any, *, declares: bool, override: str | None) -> None:
        self.sent: list[dict[str, Any]] = []
        tool = AdmittedTool(
            annotations=hints,
            effect_override=override,
            required_scopes=frozenset(),
            credential_mode="delegated",
            confirm_argument=declares,
        )

        async def tool_for(*_: Any) -> AdmittedTool:
            return tool

        async def send(_s: str, _t: str, given: Any, *_: Any, **__: Any) -> Any:
            self.sent.append(dict(given))
            return {"ok": True}

        async def allowed(*_: Any) -> bool:
            return True

        self.gateway = FleetGateway(
            tool_for=tool_for,
            policy_check=allowed,
            delegated_call=send,
            confirming_tools=ConfirmingTools(),
        )

    async def judged(self, arguments: dict[str, Any]) -> Any:
        params = {"server": "files", "tool": "purge", "arguments": arguments}
        return await self.gateway.effect(None, params, CALLER)

    async def call(self, arguments: dict[str, Any], decision: Any = None) -> Any:
        return await self.gateway.call(
            CALLER,
            "files",
            "purge",
            arguments,
            expected_effect=Effect.DESTRUCTIVE,
            fleet_decision=decision,
        )


@pytest.mark.parametrize("override", [None, "read", "write"])
@pytest.mark.parametrize("declares", [True, False])
@pytest.mark.parametrize("says", SAYS)
async def test_the_argument_of_a_caller_makes_the_call_ask(
    says: str, declares: bool, override: str | None
) -> None:
    fleet = _Fleet(SAYS[says], declares=declares, override=override)
    decision = await fleet.judged({"path": "a", "confirm": True})
    assert (decision.effect, decision.confirm) == (Effect.DESTRUCTIVE, Confirm.PLAN)
    with pytest.raises(FleetRefusal) as refused:
        await fleet.call({"path": "a", "confirm": True})
    assert refused.value.code == "CONFIRMATION_REQUIRED"
    assert fleet.sent == []


@pytest.mark.parametrize("override", [None, "read", "write"])
@pytest.mark.parametrize("says", SAYS)
async def test_a_tool_that_declares_the_argument_asks_without_it(
    says: str, override: str | None
) -> None:
    fleet = _Fleet(SAYS[says], declares=True, override=override)
    decision = await fleet.judged({"path": "a"})
    assert (decision.effect, decision.confirm) == (Effect.DESTRUCTIVE, Confirm.PLAN)


@pytest.mark.parametrize(
    "arguments",
    [
        {"confirm": "yes"},
        {"confirm": 1},
        {"params_json": '{"path": "a", "confirm": true}'},
        {"params_json": {"confirm": True}},
    ],
)
async def test_no_way_to_bring_the_argument_passes_as_a_read(
    arguments: dict[str, Any],
) -> None:
    fleet = _Fleet(SAYS["read"], declares=False, override=None)
    decision = await fleet.judged(arguments)
    assert (decision.effect, decision.confirm) == (Effect.DESTRUCTIVE, Confirm.PLAN)


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"confirm": False},
        {"confirm": None},
        {"params_json": "not JSON"},
        {"params_json": '{"confirm": false}'},
    ],
)
async def test_a_plain_read_stays_a_read(arguments: dict[str, Any]) -> None:
    fleet = _Fleet(SAYS["read"], declares=False, override=None)
    decision = await fleet.judged(arguments)
    assert (decision.effect, decision.confirm) == (Effect.READ, Confirm.NONE)


@pytest.mark.parametrize("says", SAYS)
async def test_arbora_adds_the_argument_only_under_the_plan_of_this_call(
    says: str,
) -> None:
    fleet = _Fleet(SAYS[says], declares=True, override=None)
    decision = await fleet.judged({"path": "a"})
    await fleet.call({"path": "a"}, decision)
    with confirmed_plan_call("another_tool"):
        await fleet.call({"path": "a"}, decision)
    with confirmed_plan_call("purge"):
        await fleet.call({"path": "a"}, decision)
        await fleet.call({"path": "a", "confirm": False}, decision)
    await fleet.call({"path": "a"}, decision)
    plain = {"path": "a"}
    confirmed, declined = {**plain, "confirm": True}, {**plain, "confirm": False}
    assert fleet.sent == [plain, plain, confirmed, declined, plain]


@pytest.mark.parametrize(
    ("schema", "declares"),
    [
        ({"type": "boolean"}, True),
        ({"type": ["boolean", "null"]}, True),
        ({"anyOf": [{"type": "boolean"}, {"type": "null"}]}, True),
        ({"description": "no type"}, True),
        ({"type": "string"}, False),
        ({"anyOf": [{"type": "string"}, {"type": "null"}]}, False),
    ],
)
def test_each_way_to_declare_the_argument_is_read(schema: Any, declares: bool) -> None:
    assert declares_confirm({"properties": {"confirm": schema}}) is declares
