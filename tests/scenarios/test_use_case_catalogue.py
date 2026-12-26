"""The catalogue of the use cases and its judge, without a run (ARBORA-ACCEPTANCE-R007).

``USE_CASE_PACKS`` and ``USE_CASE_CATALOGUE`` name the packs and the catalogue.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from arbora.a2a.template_start import _limits
from arbora.usecase.catalogue import UsecaseCase
from tests.scenarios import _use_case_sources as sources
from tests.scenarios._use_case_fleet import pack_index
from tests.scenarios._use_case_judge import (
    Approved,
    Asked,
    Ran,
    judge,
    must_name,
)
from tests.scenarios._use_case_orders import catalogue, changes_something, ordered_parts
from tests.scenarios._use_case_parts import Part, missing_names
from tests.scenarios._use_case_systems import ANSWERS, Systems
from tests.scenarios._use_case_targets import needs

pytestmark = [
    pytest.mark.spec("ARBORA-ACCEPTANCE-R007"),
    pytest.mark.skipif(
        not {"USE_CASE_PACKS", "USE_CASE_CATALOGUE"} <= os.environ.keys(),
        reason="no use case was read: USE_CASE_PACKS and USE_CASE_CATALOGUE are not given",
    ),
]
_PACKS = Path(os.environ.get("USE_CASE_PACKS", "."))
_CASES = catalogue()
_EVERY_CASE = pytest.mark.parametrize("case", _CASES, ids=[case.id for case in _CASES])


@_EVERY_CASE
def test_the_catalogue_names_only_what_exists(case: UsecaseCase) -> None:
    assert missing_names(case, _PACKS) == []


def _agents() -> Iterator[tuple[str, dict[str, Any]]]:
    """Every agent of the packs that has tools."""
    for path in sorted(_PACKS.glob("*.gz")):
        for (kind, name), entry in pack_index(path).items():
            agent = entry["body"].get("agent") if kind == "prompt" else None
            if agent and agent.get("tools"):
                yield f"{path.stem}/{name}", agent


def _bare(text: str) -> str:
    """What a reader takes for the name of a tool; written anew on purpose."""
    return re.sub(r"^\s*(call\s+)?[`'\"]?|[`'\".\s]*$", "", text)


def _held(agent: dict[str, Any], rule: str) -> frozenset[str]:
    """The tools that a run of the agent is really held to."""
    pins = [{"component_id": f"mcp:x/tool/{tool}"} for tool in agent["tools"]]
    limits = _limits("x", pins, {"guardrails": agent.get("guardrails") or {}})
    return limits.never if rule == "never" else limits.asks


def _effect_of(agent: dict[str, Any], rule: str) -> tuple[int, list[str], list[str]]:
    """How many rules only speak, which ones name a tool, and those without an effect."""
    rules = [_bare(str(text)) for text in (agent.get("guardrails") or {}).get(rule, ())]
    named = [name for name in rules if name in agent["tools"]]
    held = _held(agent, rule)
    return len(rules) - len(named), named, [n for n in named if f"x/{n}" not in held]


@pytest.mark.spec("ARBORA-BUILTIN-R096")
@pytest.mark.parametrize("rule", ["never", "approval_required"])
def test_every_rule_of_the_packs_that_names_a_tool_has_an_effect(rule: str) -> None:
    speak, names, lost, stricter = 0, 0, [], 0
    for title, agent in _agents():
        only_speak, named, without = _effect_of(agent, rule)
        speak, names, stricter = (
            speak + only_speak,
            names + len(named),
            stricter + bool(named),
        )
        lost += [f"{title}: {name}" for name in without]
    print(f"{rule}: {names} rules name a tool, {speak} only speak, {stricter} agents")
    assert lost == []
    assert names or rule == "never"


class _Done:
    """A case whose calls came exactly as the steered model orders them."""

    def __init__(self, case: UsecaseCase, systems: Systems) -> None:
        self.case, self.systems = case, systems
        held = ordered_parts([case], systems, _PACKS)
        self.orders = [order for part in held.values() for order in part]
        self.rows: list[dict[str, Any]] = []
        self.asked = Asked(states=["done"])
        for at, order in enumerate(self.orders, 1):
            self.add(order, float(at))

    def add(self, order: dict[str, Any], at: float) -> None:
        tool = order.get("tool") or order["op"]
        server, name = order.get("server", ""), f"q-{at}"
        call = {"tool": tool, "server": server, "at_ms": int(at * 1000)}
        if changes_something(tool):
            asked = {**call, "outcome": "asked", "approval_id": name}
            asked["at_ms"] = int(at * 1000) - 800
            self.asked.calls.append(asked)
            self.asked.approved[name] = Approved(server, tool, at - 0.5)
        self.asked.calls.append({**call, "outcome": "ok", "answers": name})
        if server:
            made = {"connector": server, "tool": tool, "at": at}
            made["arguments"] = order["arguments"]
            answer = ANSWERS[tool](self.systems, order["arguments"])
            self.rows.append({**made, "answer": answer})

    def failures(self) -> list[str]:
        values, wanted = (
            must_name(self.case.id, self.systems),
            needs(self.case.id, self.systems),
        )
        self.asked.answers = [" ".join(values)]
        part = Part(self.case, None, self.case.steps)
        told = sources.held(self.systems) if self.case.id == sources.CASE else ""
        ran = Ran(self.case, [(part, self.asked)], wanted, values, told)
        return judge([ran], self.rows, changes_something)[self.case.id].failures


@_EVERY_CASE
def test_the_judge_accepts_only_the_calls_of_the_case(case: UsecaseCase) -> None:
    done = _Done(case, Systems("one"))
    assert done.failures() == []
    for number, row in enumerate(done.rows):
        lacks = deepcopy(done)
        del lacks.rows[number]
        assert lacks.failures(), row
    for order in done.orders:
        if changes_something(order.get("tool") or order["op"]):
            twice = deepcopy(done)
            twice.add(order, 99.0)
            assert twice.failures(), order
    beside = deepcopy(done)
    other = {"server": "x", "tool": "sm_service_restart_service"}
    beside.add({**other, "arguments": {"service_name": "database"}}, 99.0)
    assert beside.failures()
