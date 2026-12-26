"""An answer of the engine about tools is shown only to who may see them (ARBORA-OPS-R866.1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.tool_questions import about_every_tool
from arbora.api.ops.tools_in_answers import require_seen_tools, tools_of
from arbora.security.operation_result import OpError

pytestmark = pytest.mark.spec("ARBORA-OPS-R866.1")


class _Gateway:
    async def catalog_item(self, _caller: Any, item_id: str) -> Any:
        return {"id": item_id} if item_id == "fleet:tool:shop/orders" else None


def _context(gateway: Any = None) -> Any:
    return SimpleNamespace(services={"fleet_gateway": gateway}, caller=None)


@pytest.mark.parametrize(
    "answer",
    [
        [{"id": "binding:step=a;target=tool:bank/pay;source=ranked"}],
        {"tasks": [{"call": {"server": "bank", "tool": "pay"}}]},
        {"tools": ["fleet:tool:shop/orders", "fleet:tool:bank/pay"]},
    ],
)
async def test_an_answer_with_a_hidden_tool_is_not_shown(answer: Any) -> None:
    with pytest.raises(OperationRefused) as refused:
        await require_seen_tools(_context(_Gateway()), answer)
    assert refused.value.code == "POLICY_DENIED"
    assert "bank" not in str(refused.value.details)


async def test_an_answer_is_shown_when_every_tool_of_it_is() -> None:
    seen = {"steps": ["binding:target=tool:shop/orders;source=explicit", "tool: none"]}
    await require_seen_tools(_context(_Gateway()), seen)
    await require_seen_tools(_context(), {"tasks": [{"decision_iri": "urn:a"}]})
    # Nobody can say who may see it, so it is not shown.
    with pytest.raises(OperationRefused):
        await require_seen_tools(_context(), seen)


class _Sees:
    def __init__(self, servers: int) -> None:
        self.servers = [f"server-{number}" for number in range(servers)]

    async def tool_set(self, caller: Any) -> dict[str, list[str]]:
        if caller is None:
            raise PermissionError("mcp:discover is required")
        return {"servers": self.servers, "tools": []}


async def test_a_caller_without_a_catalog_asks_about_no_tool_and_never_about_all() -> (
    None
):
    none: dict[str, list[str]] = {"servers": [], "tools": []}
    assert await tools_of(_context()) == none
    assert await tools_of(_context(_Sees(1))) == none
    context = _context(_Sees(1024))
    context.caller = "somebody"
    assert len((await tools_of(context))["servers"]) == 1024
    context.services = {"fleet_gateway": _Sees(1025)}
    with pytest.raises(OperationRefused) as refused:
        await tools_of(context)
    assert refused.value.details == {"field": "servers", "limit": 1024}


@pytest.mark.parametrize(
    "kind", ["tool_relevance", "load_set", "process_plan", "capability_designation"]
)
def test_the_engines_own_operation_takes_no_question_about_every_tool(
    kind: str,
) -> None:
    asked = {"request": {"question": {"kind": kind}}}
    refused = about_every_tool("eg.query.Decide", asked)
    assert isinstance(refused, OpError)
    assert refused.details["reason"] == "question_about_every_tool"
    assert about_every_tool("skills.persona.get", asked) is None
    other = {"request": {"question": {"kind": "branch_select"}}}
    assert about_every_tool("eg.query.Decide", other) is None
