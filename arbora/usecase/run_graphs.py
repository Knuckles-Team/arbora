"""One use case as the graph of agents that a run follows (ARBORA-FLEET-R100.4).

Every step that calls a tool belongs to the agent that the case names for it, and to the
person's assistant when the case names none. A step that only thinks, and names no agent,
is done by the run itself. The last step writes the answer in the form of the case.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.agent_names import FLEET_AGENT_NAME
from arbora.core.run_graph import ANSWER_STEP, GraphStep, RunGraph, StepAgent
from arbora.usecase.catalogue import (
    ARBORA_OWNER,
    BUILTIN_PREFIX,
    CaseStep,
    UsecaseCase,
    UsecaseCatalogue,
)
from arbora.usecase.step_graph import StepGraph, step_graph_for

__all__ = [
    "WORKFLOW_PREFIX",
    "UsecaseGraphs",
    "asked_inputs",
    "graph_of_case",
    "render_answer_form",
]

#: A use case is started as the workflow ``usecase/<id>``, the name of its prompt.
WORKFLOW_PREFIX = "usecase/"
#: The server name of the connector that a package makes; ``None`` when there is none.
ServerOf = Callable[[str], str | None]


def _refused(code: str, **details: Any) -> OperationRefused:
    return OperationRefused(code, details)


def render_answer_form(case: UsecaseCase) -> str:
    """The answer, in the form the catalogue promises: an intro and cited statements."""
    lines = [case.answer_intro or case.question]
    lines += [
        f"- {s.text} (from: {', '.join(s.from_) if s.from_ else 'the run'})"
        for s in case.answer_statements
    ]
    return "\n".join(lines)


def _agent_of(step: CaseStep, server_of: ServerOf) -> StepAgent | None:
    if step.agent:
        owner, _, prompt = step.agent.partition("/prompts/")
        if owner == ARBORA_OWNER:
            return StepAgent(prompt.removeprefix(BUILTIN_PREFIX), "named-agent")
        server = server_of(owner)
        if server is None:
            raise _refused(
                "POLICY_DENIED", reason="connector_not_connected", connector=owner
            )
        return StepAgent(f"{server}/{prompt}", "template")
    if step.tool or step.operation is not None:
        return StepAgent(FLEET_AGENT_NAME, "default-agent")
    return None


def _call_line(step: CaseStep, server_of: ServerOf) -> str:
    if step.operation is not None:
        return f"Use the operation {step.operation['id']}."
    if not step.tool:
        return "Think about what the earlier steps found. Call no tool."
    if not step.connector:
        return f"Use the operation {step.tool}."
    return f"Use the tool {step.tool} of {server_of(step.connector) or step.connector}."


def _prompt(
    case: UsecaseCase, step: CaseStep, given: Mapping[str, str], server_of: ServerOf
) -> str:
    """What the agent of one step is told; the results of others are added as data."""
    lines = [
        f"Your task is one step of a larger question: {step.label or step.id}.",
        _call_line(step, server_of),
        f"The whole question is: {case.question}",
        *(f"The person said: {label}: {text}" for label, text in given.items()),
        "Do only this step. Others do the rest. Say what you found, with its source.",
    ]
    return "\n".join(lines)


def _answer(case: UsecaseCase, graph: StepGraph) -> GraphStep:
    """The closing step; it reads the result of every step, so nothing is told on hearsay."""
    prompt = "\n".join(
        [
            f"Answer the question: {case.question}",
            "Write the answer from the results of the steps and from nothing else.",
            "Name for each statement the step that it comes from.",
            "Say plainly what is missing when a step has no result.",
            "The answer has this form. Its sentences are examples and no facts:",
            render_answer_form(case),
        ]
    )
    name = ANSWER_STEP
    while name in graph.nodes:
        # A case can have a step of this name itself.
        name += "_"
    return GraphStep(name, "Answer", prompt, tuple(graph.nodes))


def _given(case: UsecaseCase, inputs: Mapping[str, str]) -> dict[str, str]:
    """What the person said, by the label of the input; refused when something is open."""
    asked = asked_inputs(case)
    if unknown := sorted(inputs.keys() - asked.keys()):
        raise _refused("INVALID_ARGUMENT", field="workflow.inputs", unexpected=unknown)
    missing = [name for name in asked if not inputs.get(name, "").strip()]
    if missing:
        raise _refused("INVALID_ARGUMENT", field="workflow.inputs", missing=missing)
    return {asked[name]: " ".join(inputs[name].split()) for name in asked}


def asked_inputs(case: UsecaseCase) -> dict[str, str]:
    """What the person has to say before a start by name, as the label of each input."""
    return {step.id: step.label or step.id for step in case.steps if _asks(step)}


def _asks(step: CaseStep) -> bool:
    source = step.source
    return step.kind == "input" and (source is None or source.from_ == "person")


def graph_of_case(
    case: UsecaseCase, inputs: Mapping[str, str], server_of: ServerOf
) -> RunGraph:
    """The graph of ``case`` with what the person said; its agents are not pinned yet."""
    return _graph(case, _given(case, inputs), server_of)


def _graph(
    case: UsecaseCase, given: Mapping[str, str], server_of: ServerOf
) -> RunGraph:
    order = step_graph_for(case)
    steps = [
        GraphStep(
            step.id,
            step.label or step.id,
            _prompt(case, step, given, server_of),
            order.after[step.id],
            _agent_of(step, server_of),
            changes=step.kind == "act",
        )
        for step in case.steps
        if step.id in order.after
    ]
    answer = _answer(case, order)
    workflow_id = f"{WORKFLOW_PREFIX}{case.id}"
    return RunGraph(workflow_id, (*steps, answer), output=answer.step_id)


class UsecaseGraphs:
    """The graphs of the bundled use cases, by the name of the workflow."""

    def __init__(self, catalogue: UsecaseCatalogue, server_of: ServerOf) -> None:
        self._catalogue = catalogue
        self._server_of = server_of

    @property
    def cases(self) -> tuple[UsecaseCase, ...]:
        """Every case that can be started."""
        return tuple(
            case for case in self._catalogue.cases if case.availability != "planned"
        )

    def in_words(self, case: UsecaseCase) -> RunGraph:
        """The graph of ``case`` for a person who asks in their own words.

        These words are the only input. Every step reads them, and one that needs more
        says so.
        """
        return _graph(case, {}, self._server_of)

    def graph_for_question(self, workflow_id: str) -> RunGraph:
        return self.in_words(self._case(workflow_id))

    def graph(self, workflow_id: str, inputs: Mapping[str, str]) -> RunGraph:
        return graph_of_case(self._case(workflow_id), inputs, self._server_of)

    def _case(self, workflow_id: str) -> UsecaseCase:
        case_id = workflow_id.removeprefix(WORKFLOW_PREFIX)
        try:
            case = self._catalogue.case(case_id)
        except KeyError:
            raise _refused("USECASE_UNKNOWN", case=case_id) from None
        if case.availability == "planned":
            raise _refused("USECASE_UNKNOWN", case=case_id, reason="planned")
        return case
