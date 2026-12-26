"""One question as several parts, each for the agent that speaks of it (ARBORA-A2A-R045.3).

A model proposes the parts, once, and names no agent. The engine decides who does each one.
The result is a graph like the one of a stored workflow: it is shown, admitted and led in
the same way, and the assistant writes the answer from what the agents delivered.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.core.agent_names import FLEET_AGENT_NAME
from arbora.core.run_graph import (
    ANSWER_STEP,
    GraphInvalid,
    GraphStep,
    RunGraph,
    StepAgent,
)

from .template_start import TEMPLATE_MODE

__all__ = [
    "ASSISTANT",
    "PartsUnusable",
    "Propose",
    "ProposedPart",
    "ProposedParts",
    "graph_of_parts",
    "only_step",
    "parts_query",
    "step_agent",
    "with_part_agents",
]

ASSISTANT = StepAgent(FLEET_AGENT_NAME, "default-agent")
#: What a person reads of a part in the plan; the agent gets the whole text.
_LABEL_CHARS = 120
#: Why a graph of proposed parts can not run.
_WHY = MappingProxyType(
    {
        "graph_waits_for_itself": "they wait for each other",
        "graph_step_unknown": "one needs a part that is not there",
        "graph_too_large": "they are too large for one run",
    }
)


class ProposedPart(BaseModel):
    """One part of a request."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, description="A short name of this part.")
    text: str = Field(
        min_length=1,
        description="What is to be done, complete enough for somebody who reads only this.",
    )
    needs: list[str] = Field(
        default_factory=list,
        description="The ids of the parts whose results this part can not do without.",
    )


class ProposedParts(BaseModel):
    """The parts of a request; one part when it is a single task."""

    model_config = ConfigDict(extra="forbid")

    parts: list[ProposedPart]


#: Asks the model once; raises ``PartsUnusable`` when it gave no proposal.
Propose = Callable[[str], Awaitable[ProposedParts]]


class PartsUnusable(Exception):
    """Why a question is not worked on in parts; ``reason`` stands in the record."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _not_used(why: str) -> PartsUnusable:
    return PartsUnusable(f"the proposed parts were not used, because {why}")


def _label(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _LABEL_CHARS else line[: _LABEL_CHARS - 3] + "..."


def _prompt(part: ProposedPart) -> str:
    return "\n".join(
        [
            f"Your task is one part of a larger request: {part.text}",
            "Do only this part. Others do the rest. Say what you found, with its source.",
        ]
    )


_ANSWER = "\n".join(
    [
        "Answer the request of the person.",
        "Write the answer from the results of the steps and from nothing else.",
        "Name for each statement the step that it comes from.",
        "Say plainly what is missing when a step has no result.",
    ]
)


def graph_of_parts(said: str, proposed: ProposedParts) -> RunGraph:
    """The parts as steps, without their agents; refused when no run could follow them.

    Arbora numbers the parts itself, so a name that the model chose is never a step.
    """
    if len(proposed.parts) == 1:
        raise PartsUnusable("it is one task")
    if not proposed.parts:
        raise _not_used("there are none")
    if max(Counter(part.id for part in proposed.parts).values()) > 1:
        raise _not_used("two of them have one name")
    names = {part.id: f"part-{at}" for at, part in enumerate(proposed.parts, 1)}
    steps = [
        GraphStep(
            names[part.id],
            _label(part.text),
            _prompt(part),
            tuple(names.get(need, need) for need in dict.fromkeys(part.needs)),
            ASSISTANT,
            # Nobody knows before what an agent will do; each call asks by its own effect.
            changes=True,
        )
        for part in proposed.parts
    ]
    answer = GraphStep(ANSWER_STEP, "Answer", _ANSWER, tuple(names.values()))
    try:
        graph = RunGraph(FLEET_AGENT_NAME, (*steps, answer), said=said)
        graph.record()
    except GraphInvalid as refused:
        raise _not_used(_WHY.get(refused.reason, "they make no plan")) from refused
    return graph


def parts_query(
    graph: RunGraph, proposed: ProposedParts, ours: StepAgent, given: frozenset[str]
) -> dict[str, Any]:
    """The question to the engine: who does each part that is not ``given`` to ``ours``."""
    texts = {f"part-{at}": part.text for at, part in enumerate(proposed.parts, 1)}
    pin = {
        "agent_id": ours.agent_id,
        "version": ours.version,
        "definition_digest": ours.definition_digest,
    }
    taken = given | {graph.output}
    return {
        "output_task_id": graph.output,
        "parts": [
            {
                "id": step.step_id,
                "text": texts.get(step.step_id, step.prompt),
                "depends_on": list(step.after),
                **({"agent": pin} if step.step_id in taken else {}),
            }
            for step in graph.steps
        ],
    }


def only_step(agent: StepAgent) -> RunGraph:
    """A graph with nothing but ``agent``, to ask about the agent alone."""
    return RunGraph("", (GraphStep(ANSWER_STEP, "", "", agent=agent),))


def step_agent(agent_id: str) -> StepAgent:
    """The agent ``agent_id`` as a step names it; it is pinned when the run is admitted."""
    if agent_id == FLEET_AGENT_NAME:
        return ASSISTANT
    return StepAgent(agent_id, TEMPLATE_MODE if "/" in agent_id else "named-agent")


def with_part_agents(graph: RunGraph, chosen: Mapping[str, str]) -> RunGraph:
    """``graph`` with the chosen agent of each part; the others stay with the assistant."""
    steps = tuple(
        replace(step, agent=step_agent(chosen[step.step_id]))
        if step.step_id in chosen
        else step
        for step in graph.steps
    )
    return replace(graph, steps=steps)
