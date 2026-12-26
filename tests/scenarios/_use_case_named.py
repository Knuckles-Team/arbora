"""A use case that its person starts by its name (ARBORA-FLEET-R100.4).

One start makes a run that leads the graph of the case. Each step with an agent is a run
of its own. The person answers the questions of these agents while the run goes on.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from arbora.core.agent_names import FLEET_AGENT_NAME
from arbora.usecase.catalogue import (
    BUNDLE_SCHEMA,
    CATALOGUE_SCHEMA,
    CaseStep,
    UsecaseCase,
    bundle_path,
    load_usecase_catalogue,
)
from tests.scenarios._use_case_fleet import server_of

__all__ = ["agents_missing", "bundled", "expected_agents", "inputs_of", "own_questions"]


#: Marks a catalogue that a run of the suite left behind.
_OWN = {"site": "the suite of the use cases"}


def inputs_of(case: UsecaseCase, said: str) -> dict[str, str]:
    """What the person says for each input step of the case."""
    return {
        step.id: said or case.question for step in case.steps if step.kind == "input"
    }


def _agent_of(step: CaseStep) -> str | None:
    if step.agent:
        owner, _, prompt = step.agent.partition("/prompts/")
        return f"{server_of(owner)}/{prompt}"
    return FLEET_AGENT_NAME if step.tool else None


def expected_agents(case: UsecaseCase) -> dict[str, str]:
    """The agent that has to do each step; a step that only thinks has none."""
    named = {step.id: _agent_of(step) for step in case.steps if step.kind != "input"}
    return {step: agent for step, agent in named.items() if agent}


def agents_missing(
    case: UsecaseCase, ran: Sequence[Mapping[str, Any]], own_calls: int
) -> list[str]:
    """What the record of the runs lacks: each step is done once, by its own agent."""
    found = {row["step"]: row for row in ran}
    failures = [
        f"step {step}: {agent} did not do it ({_how(found.get(step))})"
        for step, agent in expected_agents(case).items()
        if _how(found.get(step)) != f"{agent} done"
    ]
    failures += [
        f"step {row['step']} belongs to another run"
        for row in ran
        if row["parent_step"] != row["step"]
    ]
    if own_calls:
        failures.append(f"the leading run made {own_calls} calls itself")
    return failures


def _how(row: Mapping[str, Any] | None) -> str:
    return "nobody" if row is None else f"{row['agent']} {row['state']}"


def own_questions(items: Sequence[Mapping[str, Any]], runs: Sequence[str]) -> list[str]:
    """The open questions that one of these ``runs`` asked."""
    return [
        str(item["approval_id"])
        for item in items
        if str(item["asked_by"].get("run_item") or "").endswith(tuple(runs))
    ]


@contextmanager
def bundled(cases: Sequence[UsecaseCase]) -> Iterator[None]:
    """The cases as the catalogue of the arbora under test, where its build puts them.

    A build that has a catalogue of its own is never touched.
    """
    path = bundle_path()
    if path.exists() and json.loads(path.read_text())["upstream"] != _OWN:
        raise RuntimeError(f"{path} exists; a run by name brings its own catalogue")
    document = {
        "schema": CATALOGUE_SCHEMA,
        "use_cases": [case.model_dump(mode="json", by_alias=True) for case in cases],
    }
    held = {"catalogue_schema": {"type": "object"}, "catalogue": document}
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps({"bundle_schema": BUNDLE_SCHEMA, "upstream": _OWN, **held})
    )
    try:
        load_usecase_catalogue(path)
        yield
    finally:
        path.unlink()
        path.parent.rmdir()
