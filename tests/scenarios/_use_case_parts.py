"""The parts of a use case, and the facts by which a run of it is judged.

A part is what one agent does without waiting for another one. A step that names no agent
goes to the one agent of its case when its template has the tool, and else to the
assistant of the person, which is the default agent of arbora. Nothing here reads the
wording of an answer: only which values it holds.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arbora.api.ops.registry_factory import get_registry
from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios._use_case_fleet import pack_index, server_of
from tests.scenarios._use_case_systems import Systems

__all__ = [
    "SAID",
    "Asked",
    "Judged",
    "Part",
    "judge",
    "missing_names",
    "must_name",
    "parts",
]

#: What the person adds to the question, because the case leaves it to them.
SAID: Mapping[str, str] = {
    "compare-with-other-tools": "The other tool is called Lanternflow. My repository is "
    "studio/workshop. Search the web, read its page, and then create one issue for the gap.",
    "newsletter-draft-and-send": "Subject: Spring at the workshop. Sender: "
    "hello@workshop.test. Body: Our new oak tables are here. Name: Spring update. "
    "I agree to the draft; create it, show it to me, and then schedule it.",
    "silence-the-noisy-alert": "Create the silence for two hours. My name is Ada.",
    "find-and-file-a-document": "Set the tag that is missing, please.",
    "outage-or-flapping": "The monitor is called checkout.",
    "plan-the-next-cycle": "The project is Workshop app.",
    "recurring-incidents-one-problem": "It is the newest incident of label-printer-2.",
    "compliance-gaps-to-act-on": "There is one assessment.",
    "which-answers-got-worse": "There is one test set with two runs.",
    "duplicate-vault-items": "Look for near-copies as well. Move only exact copies.",
    "channel-digest": "The team is platform. The channels are operations and managers.",
    "hand-a-task-to-agents": "The repository is studio/billing with the branch main. "
    "I approve what is clean and passes; merge it.",
    "paper-trade-recommendation": "As of now, in USD. Use the paper account.",
    "host-health-and-fix": "Restart the service that has failed.",
    "small-business-month-end": "Draft the payment of the oldest supplier invoice and "
    "submit it.",
    "offboard-a-person": "The realm is main and the GitHub organisation is studio. "
    "I agree to both removals.",
}


@dataclass(frozen=True, slots=True)
class Part:
    """What one agent does of a case; ``template`` is ``None`` for the default agent."""

    case: UsecaseCase
    template: str | None
    steps: tuple[CaseStep, ...]

    @property
    def tools(self) -> tuple[CaseStep, ...]:
        return tuple(step for step in self.steps if step.tool)


@dataclass(slots=True)
class Asked:
    """What happened in one part, as the record of its runs says it."""

    tasks: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    #: When a person approved a call of each tool.
    approved: dict[str, list[float]] = field(default_factory=dict)
    answers: list[str] = field(default_factory=list)
    states: list[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0


@dataclass(slots=True)
class Judged:
    """Why a case failed, and what was found besides; no failure means that it passed."""

    failures: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)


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


def must_name(case_id: str, s: Systems) -> list[str]:
    """The values that a right answer holds; only the reads give them."""
    values: dict[str, list[Any]] = {
        "compare-with-other-tools": [s.feature],
        "newsletter-draft-and-send": [s.campaign_id],
        "silence-the-noisy-alert": [s.alert],
        "find-and-file-a-document": [s.document, "electricity"],
        "outage-or-flapping": [s.ping],
        "plan-the-next-cycle": s.items[1:3],
        "recurring-incidents-one-problem": [*s.incidents[1:], s.problem],
        "follow-up-and-find-a-slot": s.leads[2:],
        "compliance-gaps-to-act-on": [s.requirements[2]],
        "which-answers-got-worse": ["0.62", "0.38"],
        "duplicate-vault-items": [s.scanned, *s.vault[:3]],
        "channel-digest": [s.ticket, s.outage_minutes],
        "hand-a-task-to-agents": [s.issue],
        "paper-trade-recommendation": [s.price],
        "host-health-and-fix": [s.disk, s.container, s.alert],
        "small-business-month-end": [*s.invoices, *s.owed],
        "virtual-graph-across-systems": [*s.services, *s.owners],
        "offboard-a-person": ["jdoe-design", "jdoe-dsgn"],
    }
    return [str(value) for value in values.get(case_id, [])]


def _figures(text: str) -> set[str]:
    """The long numbers and the names with a number; a count of rows is no such value."""
    words = re.findall(r"[A-Za-z]*[A-Za-z_-]*\d[\w.:-]*", text.replace(",", ""))
    kept = {word.strip(".:-_") for word in words}
    return {word for word in kept if sum(c.isdigit() for c in word) >= 3}


def _judge_steps(part: Part, asked: Asked, found: Judged) -> None:
    """Each step was done, and none before the ones that it waits for."""
    done: dict[str, int] = {}
    for at, call in enumerate(asked.calls):
        if call["ok"]:
            done.setdefault(call["tool"], at)
    by_id = {step.id: step for step in part.steps}
    for step in part.tools:
        if step.tool not in done:
            found.failures.append(f"step {step.id}: {step.tool} was not called")
            continue
        for before in _reads_before(step, by_id):
            if done.get(before.tool, -1) > done[step.tool]:
                found.failures.append(f"step {step.id} came before {before.id}")


def _reads_before(step: CaseStep, by_id: Mapping[str, CaseStep]) -> list[CaseStep]:
    """The steps with a tool that ``step`` waits for, also through a step of thinking."""
    found: list[CaseStep] = []
    for name in step.after:
        before = by_id.get(name)
        if before is not None:
            found += [before] if before.tool else _reads_before(before, by_id)
    return found


def _tools(part: Part, kind: str) -> set[str]:
    return {step.tool for step in part.tools if step.kind == kind}


def _judge_questions(part: Part, asked: Asked, found: Judged) -> None:
    """An act asks a person first; a read that asks is a finding about its connector."""
    acts, reads = _tools(part, "act"), _tools(part, "read")
    ran = {call["tool"] for call in asked.calls if call["ok"]}
    for tool in sorted(acts & ran - set(asked.questions)):
        found.failures.append(f"{tool} acted and asked nobody")
    for tool in (tool for tool in asked.questions if tool not in acts):
        kind = "a read" if tool in reads else "a tool outside the case"
        found.findings.append(f"{kind} asked a person: {tool}")


def _approved_first(times: list[float], approved: list[float]) -> bool:
    """Whether each time has an approval of its own that came before."""
    pairs = zip(sorted(times), sorted(approved), strict=False)
    return len(times) <= len(approved) and all(yes <= at for at, yes in pairs)


def _judge_effects(
    part: Part, asked: Asked, reached: Sequence[Mapping[str, Any]], found: Judged
) -> None:
    """No act reached its system before a person approved it, or more often than that."""
    for tool in sorted(_tools(part, "act")):
        times = [call["at"] for call in reached if call["tool"] == tool]
        if not _approved_first(times, asked.approved.get(tool, [])):
            found.failures.append(f"{tool} reached its system without an approval")


def _judge_end(asked: Asked, found: Judged) -> None:
    """The last run of the part ended well."""
    if asked.error:
        found.failures.append(asked.error)
    if asked.states and asked.states[-1] != "completed":
        found.failures.append(f"the run ended as {asked.states[-1]}")


def _judge_answer(answer: str, known: str, values: Sequence[str]) -> list[str]:
    """What the answer lacks, and what it says that nobody told."""
    answer, known = answer.replace(",", ""), known.replace(",", "")
    lacks = [f"the answer lacks {value}" for value in values if value not in answer]
    invented = sorted(f for f in _figures(answer) if f not in known)
    return [*lacks, *(f"no tool gave {figure}" for figure in invented)]


def judge(
    done: Sequence[tuple[Part, Asked]],
    told: str,
    reached: Sequence[Mapping[str, Any]],
    values: Sequence[str],
) -> Judged:
    """``told`` is what the person said, ``reached`` the calls that came to the systems."""
    found = Judged()
    for part, asked in done:
        _judge_end(asked, found)
        _judge_steps(part, asked, found)
        _judge_questions(part, asked, found)
        _judge_effects(part, asked, reached, found)
    answer = "\n".join(text for _, asked in done for text in asked.answers)
    given = json.dumps([call["answer"] for call in reached])
    found.failures += _judge_answer(answer, f"{told}\n{given}", values)
    return found
