"""What one agent run may call, whoever asks for it (ARBORA-A2A-R034).

The admission writes the limits into the durable record of the run. Every attempt binds
them again from there, and the invoke pipeline checks each call against them before it
leaves. Limits only ever become narrower: a run inside a run has at most what the run
around it has.

A tool has one kind of name here: ``<connector>/<tool>`` for a connector's tool and the
operation id for an operation of arbora (ARBORA-A2A-R034.2).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

__all__ = [
    "NO_LIMITS",
    "RUN_LIMIT_EXCEEDED",
    "RUN_STEPS",
    "RunLimitExceeded",
    "RunLimits",
    "bind_run_limits",
    "call_name",
    "named_tool",
    "only_told",
    "refuse_unnamed_call",
    "run_limits",
    "tool_name",
    "tools_of_rules",
]

_CALL = "call "
RUN_LIMIT_EXCEEDED = "RUN_LIMIT_EXCEEDED"
#: What a run does for itself: it reads what it waits for, and records how it went. These
#: need no entry in a list, so every run can finish itself.
RUN_STEPS = frozenset(
    {
        "approvals.get",
        "ecosystem.brief",
        "ecosystem.lookup",
        "memories.recall",
        "memories.record",
        "runs.envelope.record",
        "runs.result.record",
        "skills.friction.report",
    }
)


class RunLimitExceeded(PermissionError):
    """A call that the limits of its run do not hold."""

    code = RUN_LIMIT_EXCEEDED


def _smaller(
    mine: frozenset[str] | None, around: frozenset[str] | None
) -> frozenset[str] | None:
    if mine is None or around is None:
        return around if mine is None else mine
    return mine & around


@dataclass(frozen=True, slots=True)
class RunLimits:
    """The limits of one run, by the names of :func:`call_name`."""

    #: ``None`` names no limit; an empty set allows no tool at all.
    tools: frozenset[str] | None = None
    #: Refused whatever else allows it, also under a bypass.
    never: frozenset[str] = frozenset()
    #: Asks a person for each call, also where the tool by itself would not.
    asks: frozenset[str] = frozenset()

    def allows(self, name: str) -> bool:
        if name in self.never:
            return False
        return self.tools is None or name in self.tools or name in RUN_STEPS

    def shows(self, op_id: str) -> bool:
        """Whether the run finds this operation; ``fleet.call`` leads to its tools."""
        return self.allows(op_id) or op_id == "fleet.call"

    def within(self, around: RunLimits) -> RunLimits:
        """These limits inside a run that has the limits ``around``."""
        return RunLimits(
            _smaller(self.tools, around.tools),
            self.never | around.never,
            self.asks | around.asks,
        )


NO_LIMITS = RunLimits()
_LIMITS: ContextVar[RunLimits] = ContextVar("arbora_run_limits", default=NO_LIMITS)


def run_limits() -> RunLimits:
    """The limits of the run that makes this call; outside of a run there are none."""
    return _LIMITS.get()


@contextmanager
def bind_run_limits(limits: RunLimits) -> Iterator[None]:
    """Hold every call made inside the block to ``limits`` and to those around it."""
    token = _LIMITS.set(limits.within(_LIMITS.get()))
    try:
        yield
    finally:
        _LIMITS.reset(token)


def tool_name(connector: str, tool: str) -> str:
    return f"{connector}/{tool}"


def named_tool(component_id: Any) -> str:
    """The name of the tool of ``mcp:<connector>/tool/<name>``."""
    return unquote(str(component_id).rsplit("/", 1)[-1])


def tool_of_rule(rule: Any, tools: Collection[str]) -> str | None:
    """The one of ``tools`` that a guardrail names, or ``None`` when it names no single one.

    The exact name of a tool names it, with or without ``call`` before it, as the checks of
    the connector's build read it. Arbora holds the run to such a rule. Every other sentence
    can only be told to the agent and shown to the person.
    """
    tool = str(rule).strip().removeprefix(_CALL).strip()
    return tool if tool in tools else None


def tools_of_rules(rules: Iterable[Any], tools: Collection[str]) -> set[str]:
    """Those of ``tools`` that one of the guardrails names."""
    return {tool for rule in rules if (tool := tool_of_rule(rule, tools))}


def only_told(rules: Iterable[Any], tools: Collection[str]) -> list[str]:
    """The guardrails that name none of ``tools``, so arbora can not enforce them."""
    return [str(rule) for rule in rules if tool_of_rule(rule, tools) is None]


def call_name(op_id: str, params: Mapping[str, Any], *, fleet_call: bool) -> str:
    """The one name of a call: a connector's tool with its connector, else the operation."""
    if not fleet_call:
        return op_id
    return tool_name(str(params.get("server") or ""), str(params.get("tool") or ""))


def refuse_unnamed_call(name: str) -> None:
    """Refuse a call that goes past the pipeline, when its run has a limit.

    Such a call names an address and not a connector, so no limit can be compared with it.
    """
    if run_limits() != NO_LIMITS:
        raise RunLimitExceeded(
            f"{RUN_LIMIT_EXCEEDED}: {name} is called outside of arbora's door, "
            "and this run is held to named tools"
        )
