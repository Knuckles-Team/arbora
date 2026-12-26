"""A use case from its prompt at the MCP door to the end of its run (ARBORA-FLEET-R099.7).

The client does only what the text of the prompt says: it starts the workflow of the case,
shows the preview, confirms it and reads the one run until it ended.
"""

from __future__ import annotations

import asyncio
import collections
import json
from pathlib import Path
from typing import Any

import pytest

from tests.scenarios import test_agent_graph_real_boot as tree
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_named import bundled

pytestmark = tree.pytestmark

_NAME = f"usecase/{tree._CASE.id}"


async def _started_by_its_prompt(stack: Any, token: str) -> dict[str, Any]:
    """The run that a client starts with the text of the prompt alone."""
    from fastmcp import Client

    async with Client(f"{stack['base_url']}/mcp", auth=token) as client:
        assert _NAME in {prompt.name for prompt in await client.list_prompts()}
        [message] = (await client.get_prompt(_NAME)).messages
        lines = message.content.text.splitlines()
        params = json.loads(next(line for line in lines if line.startswith("{")))
        assert "`idempotency_key`" in message.content.text
        call = {"op": "agents.run", "params": params, "idempotency_key": "prompt-1"}
        first = {**call, "require_plan": True}
        shown = (await client.call_tool("act", first)).structured_content
        assert shown["ok"] is True and "plan" in shown["meta"], json.dumps(
            shown["error"]
        )
        plan = {"plan_ref": shown["meta"]["plan"]["plan_ref"], "execute": True}
        begun = (await client.call_tool("act", {**first, **plan})).structured_content
        assert begun["ok"] is True, begun
        read = {"op": "agents.tasks.get", "params": {"task_id": _task(begun)["id"]}}
        found = (await client.call_tool("ask", read)).structured_content
        assert _task(found)["task_id"] == _task(begun)["id"], found
        return _task(begun)


def _task(answer: dict[str, Any]) -> dict[str, Any]:
    held = answer["result"]
    return dict(held.get("value") or held)


def _worked(person: Any, fleet: Any, task: dict[str, Any]) -> tuple[Any, Any]:
    """Which steps asked the model, and which tools their agents called, until the end."""
    tree._until(
        person, lambda: tree._state(person, task) in cases._ENDED, "the end of the run"
    )
    assert tree._state(person, task) == "done", person.answer_of(task["id"])
    called = collections.Counter(call["tool"] for call in fleet.calls())
    return dict(tree._Model.asked), called


@pytest.mark.spec("ARBORA-FLEET-R099.7")
def test_a_prompt_and_a_name_start_the_same_agents_and_both_end(tmp_path: Path) -> None:
    served = template._served(tmp_path, tree._gated)
    with bundled([tree._CASE]), served as (person, fleet, stack):
        tree._Model.may_go_on.set()
        tree._Model.asked.clear()
        first = asyncio.run(_started_by_its_prompt(stack, person.asks._token()))
        by_prompt, called = _worked(person, fleet, first)
        # Each agent did its step once, and the client did none of them.
        assert by_prompt == dict.fromkeys(tree._TOOLS, 1)
        assert called == collections.Counter(step.tool for step in tree._CASE.steps)

        tree._Model.asked.clear()
        second = person.start_named(tree._CASE, tree._CASE.question, "")
        by_name, both = _worked(person, fleet, second)
        assert by_name == by_prompt and both == called + called
        runs = [person.state(task["id"], []) for task in (first, second)]
        # The same graph; only the agents' own runs are others.
        graphs = [
            [{**step, "run_id": None} for step in run["graph"]["steps"]] for run in runs
        ]
        assert graphs[0] == graphs[1]
        assert {run["choice"]["id"] for run in runs} == {_NAME}
