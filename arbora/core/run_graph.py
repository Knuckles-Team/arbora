"""The graph of agents that one run is led through (ARBORA-A2A-R043).

A run with a graph does no step in the place of its agents. The graph is fixed when the
run is admitted and stands in its durable record; the harness carries it out and the host
starts each agent. This module knows only the data: which step waits for which, who does
it, and what is missing when a step had no result.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import Any

__all__ = [
    "ANSWER_STEP",
    "GRAPH_BYTES",
    "PARENT_KEY",
    "GraphInvalid",
    "GraphStep",
    "RunGraph",
    "StepAgent",
    "StepEnd",
    "missing_lines",
    "missing_steps",
]

#: The last step, in which the assistant writes the answer from what the others delivered.
ANSWER_STEP = "answer"
#: What a graph may take of the record of its run, whose metadata hold 64 KiB in all.
GRAPH_BYTES = 40_960
#: Where the durable record of a child names the run and the step that it works for.
PARENT_KEY = "a2a_parent_step"
#: Why a step did not start: one that it needs has no result.
NEEDS = "needs:"


class GraphInvalid(ValueError):
    """A graph that no run can follow; ``reason`` is a closed code."""

    def __init__(self, reason: str, step: str = "") -> None:
        super().__init__(f"{reason}: {step}" if step else reason)
        self.reason = reason
        self.step = step


@dataclass(frozen=True, slots=True)
class StepAgent:
    """One agent; ``version`` and ``definition_digest`` are set when the run is admitted."""

    agent_id: str
    #: How the engine knows it: a template of a connector, or an agent of the library.
    mode: str
    version: str = ""
    definition_digest: str = ""

    @property
    def is_pinned(self) -> bool:
        return bool(self.version and self.definition_digest)


@dataclass(frozen=True, slots=True)
class GraphStep:
    """One step. Without an ``agent`` the assistant of the person thinks and calls nothing."""

    step_id: str
    label: str
    prompt: str
    after: tuple[str, ...] = ()
    agent: StepAgent | None = None
    #: Whether the step may change something outside.
    changes: bool = False


@dataclass(frozen=True, slots=True)
class RunGraph:
    """The steps of one run, checked: every one is reachable and none waits for itself."""

    workflow_id: str
    steps: tuple[GraphStep, ...]
    output: str = ANSWER_STEP
    #: The digest under which the engine admitted the plan.
    plan_digest: str = ""
    #: The message of the person who started the run; every step reads it.
    said: str = ""

    def __post_init__(self) -> None:
        _require_order(self.steps, self.output)

    def step(self, step_id: str) -> GraphStep | None:
        return next((step for step in self.steps if step.step_id == step_id), None)

    def prompt_of(self, step: GraphStep) -> str:
        """What the doer of ``step`` is told, without the results of earlier steps."""
        return (
            f"{step.prompt}\n\nThe person said:\n{self.said}"
            if self.said
            else step.prompt
        )

    @property
    def agents(self) -> tuple[StepAgent, ...]:
        """Every agent of the graph, once."""
        named = (step.agent for step in self.steps if step.agent is not None)
        return tuple(dict.fromkeys(named))

    def with_agents(self, found: Callable[[StepAgent], StepAgent]) -> RunGraph:
        steps = tuple(
            step if step.agent is None else replace(step, agent=found(step.agent))
            for step in self.steps
        )
        return replace(self, steps=steps)

    def record(self) -> dict[str, Any]:
        """The graph as the durable record of its run holds it."""
        kept = json.loads(json.dumps(asdict(self)))
        if len(_encoded(kept)) > GRAPH_BYTES:
            raise GraphInvalid("graph_too_large")
        return dict(kept)

    @classmethod
    def of_record(cls, kept: Any) -> RunGraph:
        """The graph of a durable record; a record that is none starts nothing."""
        try:
            steps = tuple(_step_of(step) for step in kept["steps"])
            return cls(
                str(kept["workflow_id"]),
                steps,
                str(kept["output"]),
                str(kept["plan_digest"]),
                str(kept["said"]),
            )
        except (KeyError, TypeError) as broken:
            raise GraphInvalid("graph_unreadable") from broken

    @property
    def digest(self) -> str:
        return "sha256:" + hashlib.sha256(_encoded(asdict(self))).hexdigest()


@dataclass(slots=True)
class StepEnd:
    """How the agent of one step ended."""

    status: str
    reason: str = ""
    child_run_id: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)


def _encoded(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _step_of(kept: Mapping[str, Any]) -> GraphStep:
    agent = kept["agent"]
    return GraphStep(
        str(kept["step_id"]),
        str(kept["label"]),
        str(kept["prompt"]),
        tuple(str(name) for name in kept["after"]),
        None if agent is None else StepAgent(**agent),
        kept["changes"] is True,
    )


def _require_order(steps: tuple[GraphStep, ...], output: str) -> None:
    """Refuse a graph with a loop, an unknown or a double step."""
    names = {step.step_id for step in steps}
    if len(names) != len(steps):
        raise GraphInvalid("graph_step_twice")
    if output not in names:
        raise GraphInvalid("graph_without_answer", output)
    for step in steps:
        if unknown := set(step.after) - names:
            raise GraphInvalid("graph_step_unknown", min(unknown))
    _require_no_loop(steps)


def _require_no_loop(steps: tuple[GraphStep, ...]) -> None:
    waits = {step.step_id: set(step.after) for step in steps}
    while waits:
        ready = [name for name, after in waits.items() if not after & waits.keys()]
        if not ready:
            raise GraphInvalid("graph_waits_for_itself", min(waits))
        for name in ready:
            del waits[name]


def missing_steps(graph: RunGraph, ends: Mapping[str, StepEnd]) -> dict[str, str]:
    """Every step without a result, by its reason; a step that needs one of them has none."""
    missing = {name: end.reason for name, end in ends.items() if end.status != "done"}
    for step in _in_order(graph.steps):
        if step.step_id == graph.output or step.step_id in missing:
            continue
        lost = next((name for name in step.after if name in missing), None)
        if lost is not None:
            missing[step.step_id] = f"{NEEDS}{lost}"
    return missing


def _in_order(steps: Iterable[GraphStep]) -> list[GraphStep]:
    """The steps, each one after those that it waits for."""
    left, order = list(steps), []
    while left:
        waiting = {step.step_id for step in left}
        order += [step for step in left if not waiting & set(step.after)]
        left = [step for step in left if waiting & set(step.after)]
    return order


def missing_lines(
    graph: RunGraph,
    ends: Mapping[str, StepEnd],
    sentence: Callable[[str], str | None],
    done: Callable[[Mapping[str, Any]], str] = lambda _details: "",
) -> str:
    """What arbora itself says below an answer about the steps that delivered nothing.

    ``sentence`` gives the plain text of a closed reason, and ``done`` that of the calls
    which an agent made before it ended without a result. The model writes the answer, so
    it could leave this out.
    """
    missing = missing_steps(graph, ends)
    told = [
        f"{_missing_line(graph, step, missing[step.step_id], sentence)} {done(_details_of(ends, step))}".rstrip()
        for step in graph.steps
        if step.step_id in missing
    ]
    if not told:
        return ""
    return "\n".join(["Arbora: these steps have no result.", *told])


def _details_of(ends: Mapping[str, StepEnd], step: GraphStep) -> Mapping[str, Any]:
    end = ends.get(step.step_id)
    return {} if end is None else end.details


def _missing_line(
    graph: RunGraph,
    step: GraphStep,
    reason: str,
    sentence: Callable[[str], str | None],
) -> str:
    agent = "" if step.agent is None else f" ({step.agent.agent_id})"
    needed = graph.step(reason.removeprefix(NEEDS))
    if reason.startswith(NEEDS) and needed is not None:
        why = f"it needs the step '{needed.label}'."
    else:
        why = sentence(reason) or f"it ended with {reason}."
    return f"- {step.label}{agent}: {why}"
