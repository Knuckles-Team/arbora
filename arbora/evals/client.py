"""One task through an MCP client: the model sees the six intent tools only (ARBORA-FLEET-R094.1).

The loop has no retry beyond the call budget: it asks the model for one action at a
time, sends it to the door, records the call and its result, and stops when the model
answers or when one call past the budget has been recorded.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from arbora.evals.profile import Profile
from arbora.evals.score import INTENT_TOOLS, Call, Transcript
from arbora.evals.tasks import Task


@dataclass(frozen=True, slots=True)
class Action:
    """What the model chose next: one tool call, or its final answer."""

    tool: str | None = None
    arguments: Mapping[str, Any] | None = None
    answer: Any = None


class Model(Protocol):
    async def next_action(
        self, prompt: str, history: Sequence[Call], tools: Sequence[str]
    ) -> Action: ...


class Door(Protocol):
    async def call(
        self, tool: str, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


async def run_task(
    task: Task, profile: Profile, model: Model, door: Door
) -> tuple[Transcript, list[str]]:
    """The transcript of one task and the model outputs that produced it."""
    calls: list[Call] = []
    outputs: list[str] = []
    final: Any = None
    limit = min(task.budget + 1, profile.max_turns)
    while len(calls) < limit:
        action = await model.next_action(
            task.prompt, tuple(calls), sorted(INTENT_TOOLS)
        )
        outputs.append(repr(action))
        if action.tool is None:
            final = action.answer
            break
        arguments = dict(action.arguments or {})
        if action.tool not in INTENT_TOOLS:
            calls.append(
                Call(
                    tool=action.tool,
                    arguments=arguments,
                    code="UNKNOWN_TOOL",
                    details={"reason": "the tool is not offered"},
                )
            )
            continue
        reply = await door.call(action.tool, arguments)
        calls.append(
            Call(
                tool=action.tool,
                arguments=arguments,
                code=str(reply.get("code", "OK")),
                details=dict(reply.get("details") or {}),
                value=reply.get("value"),
            )
        )
    return Transcript(calls=tuple(calls), final=final), outputs
