"""The parts of a use case.

A part is what one agent does without waiting for another one. A step that names no agent
goes to the one agent of its case when its template has the tool, and else to the
assistant of the person, which is the default agent of arbora.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from arbora.api.ops.registry_factory import get_registry
from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios._use_case_fleet import pack_index, server_of

__all__ = ["Part", "missing_names", "parts", "split_by"]


@dataclass(frozen=True, slots=True)
class Part:
    """What one agent does of a case; ``template`` is ``None`` for the default agent."""

    case: UsecaseCase
    template: str | None
    steps: tuple[CaseStep, ...]

    @property
    def tools(self) -> tuple[CaseStep, ...]:
        return tuple(step for step in self.steps if step.tool)


def _template(agent: str) -> str:
    owner, _, prompt = agent.partition("/prompts/")
    return f"{server_of(owner)}/{prompt}"


def _tools_of(template: str, packs: Path) -> set[str]:
    server, _, prompt = template.partition("/")
    held = pack_index(packs / f"{server}.gz").get(("prompt", prompt))
    return set(held["body"]["agent"]["tools"]) if held else set()


def _tool_steps(case: UsecaseCase, *, of_arbora: bool) -> list[CaseStep]:
    """The steps that call an operation of arbora itself, or a tool of a connector."""
    return [s for s in case.steps if s.tool and (not s.connector) is of_arbora]


def _missing_operations(case: UsecaseCase) -> list[str]:
    served = {op.id for op in get_registry()}
    own = {step.tool for step in _tool_steps(case, of_arbora=True)}
    return [f"operation {name}" for name in sorted(own - served)]


def missing_names(case: UsecaseCase, packs: Path) -> list[str]:
    """The tools and agents that the case names and no released connector has."""
    wanted = {
        ("tool", server_of(s.connector), s.tool)
        for s in _tool_steps(case, of_arbora=False)
    }
    named = {_template(s.agent).partition("/") for s in case.steps if s.agent}
    wanted |= {("prompt", server, prompt) for server, _, prompt in named}
    missing = _missing_operations(case)
    for kind, server, name in sorted(wanted):
        path = packs / f"{server}.gz"
        if not path.is_file() or (kind, name) not in pack_index(path):
            missing.append(f"{kind} {server}/{name}")
    return missing


def _owner(step: CaseStep, agents: Sequence[str], packs: Path) -> str | None:
    if step.agent:
        return _template(step.agent)
    if len(agents) == 1 and (not step.tool or step.tool in _tools_of(agents[0], packs)):
        return agents[0]
    return None


def parts(case: UsecaseCase, packs: Path) -> list[Part]:
    """What the agents do one after the other, each as far as it gets without the others."""
    agents = list(dict.fromkeys(_template(s.agent) for s in case.steps if s.agent))
    left = {step.id: step for step in case.steps if step.kind != "input"}
    owners = {key: _owner(step, agents, packs) for key, step in left.items()}
    found: list[Part] = []
    while left:
        turns = [(_reach(left, owners, name), name) for name in [*agents, None]]
        steps, name = max(turns, key=lambda turn: len(turn[0]))
        assert steps, f"the steps of {case.id} wait for each other"
        found.append(Part(case, name, tuple(steps)))
        for step in steps:
            del left[step.id]
    return found


def as_one_question(case: UsecaseCase, packs: Path) -> list[Part]:
    """The case as a person asks it: once, and nobody says which step comes when.

    A case for one agent stays with it. Any other goes whole to the person's assistant.
    """
    found = parts(case, packs)
    if len(found) == 1:
        return found
    return [Part(case, None, tuple(s for s in case.steps if s.kind != "input"))]


def split_by(question_only: bool) -> Callable[[UsecaseCase, Path], list[Part]]:
    """How a round asks its cases: each one whole, or in the parts of its agents."""
    return as_one_question if question_only else parts


def _reach(
    left: Mapping[str, CaseStep], owners: Mapping[str, str | None], name: str | None
) -> list[CaseStep]:
    """The steps that this agent can do now, one after the other."""
    waits = set(left)
    steps: list[CaseStep] = []
    for step in left.values():  # the catalogue lists a step after the ones it waits for
        if owners[step.id] == name and not waits & set(step.after):
            steps.append(step)
            waits.discard(step.id)
    return steps
