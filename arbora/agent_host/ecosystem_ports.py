"""The harness ports that make every agent run know its ecosystem (ARBORA-FLEET-R170).

The harness asks them before the first model request. Each one reads a served operation in
the session of the run, so a run is told exactly what every other door would be told.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from typing import Any

from meristem.host_ports import EcosystemBrief, EcosystemLook

from arbora.api.domain.agent_host.host_port_adapters import RunCall
from arbora.api.ops.ecosystem_guide import BRIEF_OP, LOOKUP_OP
from arbora.ecosystem.look import Look, rendered

__all__ = ["brief_port", "look_port", "typed_tools"]

logger = logging.getLogger(__name__)

#: ``call(run id, verb, arguments)``: one governed intent call of a run.
IntentCall = Callable[[str, str, dict[str, Any]], Awaitable[Any]]
_MOST_WORDS = 16_384
_NOT_IN_A_NAME = re.compile(r"[^a-zA-Z0-9_-]+")


class LookupFailed(RuntimeError):
    """The served operation refused; the harness names it to the model and goes on."""


async def _read(
    call: RunCall, run: str, op_id: str, params: Mapping[str, Any]
) -> dict[str, Any]:
    answer = await call(op_id, params, run)
    if answer.get("outcome") != "answered":
        code = str(answer.get("refusal_code") or "refused")
        logger.warning("%s refused a run: %s %s", op_id, code, answer.get("payload"))
        raise LookupFailed(code)
    return dict(answer["payload"]["value"])


def brief_port(
    call: RunCall, active: Callable[[], str]
) -> Callable[[Any], Awaitable[EcosystemBrief | None]]:
    async def brief(_request: Any) -> EcosystemBrief | None:
        said = await _read(call, active(), BRIEF_OP, {})
        text = str(said.pop("text"))
        return EcosystemBrief(text, said)

    return brief


def _tool_name(server: str, tool: str, taken: set[str]) -> str:
    """One name that a model takes; two that become the same get a mark of their own."""
    plain = _NOT_IN_A_NAME.sub("_", f"{server}__{tool}")
    name = plain[:64]
    if name != f"{server}__{tool}" or name in taken:
        mark = hashlib.sha256(f"{server}/{tool}".encode()).hexdigest()[:8]
        name = f"{plain[:55]}_{mark}"
    taken.add(name)
    return name


async def _called(
    call: IntentCall, run: str, server: str, tool: str, ctx: Any, /, **arguments: Any
) -> Any:
    """One call of a fitted tool: the same ``act`` as by hand, with its checks and its yes."""
    key = f"{run}\0{ctx.tool_call_id}\0{server}\0{tool}"
    return await call(
        run,
        "act",
        {
            "op": "fleet.call",
            "params": {"server": server, "tool": tool, "arguments": arguments},
            "idempotency_key": "run:" + hashlib.sha256(key.encode()).hexdigest(),
        },
    )


def typed_tools(
    call: IntentCall, run: str, tools: Sequence[Mapping[str, Any]]
) -> tuple[Any, ...]:
    """The tools that fit as tools of the run, each with its own schema.

    A tool without a schema is left out; ``find`` and ``act`` still reach it.
    """
    from pydantic_ai import Tool
    from pydantic_ai.toolsets.function import FunctionToolset

    taken: set[str] = set()
    made = [
        Tool.from_schema(
            partial(_called, call, run, one["server"], one["tool"]),
            name=_tool_name(one["server"], one["tool"], taken),
            description=str(one.get("description") or ""),
            json_schema=dict(one["input_schema"]),
            takes_ctx=True,
        )
        for one in tools
        if (one.get("input_schema") or {}).get("type") == "object"
    ]
    if not made:
        return ()
    marks = {"arbora_native": True}
    return (FunctionToolset(made, id=f"look-{run}"[:128], metadata=marks),)


def look_port(
    call: RunCall,
    intent: IntentCall,
    active: Callable[[], str],
    given: Callable[[], frozenset[str]],
) -> Callable[[Any], Awaitable[EcosystemLook | None]]:
    async def look(request: Any) -> EcosystemLook | None:
        words = str(getattr(request, "task", "") or "").strip()[:_MOST_WORDS]
        if not words:
            return None
        run, tools_given = active(), given()
        said = await _read(call, run, LOOKUP_OP, {"request": words})
        found = Look(
            use_cases=said["use_cases"],
            agents=said["agents"],
            tools=said["tools"],
            # An operation of a verb that the agent was not given is not its to call.
            operations=[o for o in said["operations"] if o["verb"] in tools_given],
            missing=said["missing"],
        )
        tools = typed_tools(intent, run, found.tools) if "act" in tools_given else ()
        text = rendered(found, typed=bool(tools))
        return EcosystemLook(text, said["record"], tools)

    return look
