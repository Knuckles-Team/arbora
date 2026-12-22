"""The usage skill shows only call shapes the door serves (ARBORA-HARNESS-PLUGINS-R024)."""

from __future__ import annotations

import ast
import asyncio
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from arbora.api.mcp.verbs import PARAMETERS, VERBS, dispatch_verb
from tests.mcp_server._served_door import describe, projection, real_registry

ROOT = Path(__file__).resolve().parents[2] / "arbora/skills"
SKILLS = ("using-arbora", "agent-builder")
#: ``tool(...)`` in the skill, across line breaks inside one code span or block.
CALL = re.compile(r"\b(find|ask|why|write|act|manage)\(((?:[^()]|\([^()]*\))*)\)", re.S)


def _calls(name: str = "using-arbora") -> list[tuple[str, dict[str, Any]]]:
    text = (ROOT / name / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[2]
    found: list[tuple[str, dict[str, Any]]] = []
    for tool, body in CALL.findall(text):
        flat = " ".join(body.split()).replace("=true", "=True")
        if "<" in flat or "..." in flat:
            continue
        call = ast.parse(f"f({flat})", mode="eval").body
        assert isinstance(call, ast.Call)
        found.append(
            (tool, {str(k.arg): ast.literal_eval(k.value) for k in call.keywords})
        )
    return found


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R024")
def test_every_call_shape_in_the_skill_is_served_as_shown() -> None:
    registry = real_registry()
    calls = [c for name in SKILLS for c in _calls(name)]
    assert len(calls) >= 12
    for tool, args in calls:
        assert tool in VERBS
        assert set(args) <= set(PARAMETERS["properties"]), (tool, args)
        op = args.get("op")
        if op is None:
            assert args.get("intent"), (tool, args)
            continue
        spec = registry.get(op)
        assert spec is not None, f"{op} is not a served operation"
        # A direct call needs the exact verb of the operation.
        if tool == "find":  # `find(op=...)` describes any operation
            continue
        assert spec.verb.value == tool, f"{op} is served under {spec.verb.value}"
        # The params match the schema the door itself returns for the operation.
        schema = asyncio.run(describe(registry, op))["params_schema"]
        if "$ref" not in schema:  # an engine method's schema is the engine's own
            jsonschema.validate(args.get("params", {}), schema)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R024")
def test_the_door_answers_as_the_skill_describes() -> None:
    door = projection()

    async def run() -> None:
        found = await dispatch_verb("find", door, intent="city layout")
        assert found["ok"] is True
        item = found["result"]["items"][0]
        for key in (
            "op",
            "verb",
            "summary",
            "params_schema",
            "scopes",
            "confirm",
            "example",
        ):
            assert key in item
        one = await dispatch_verb("find", door, op="fleet.city.edit_layer.put")
        assert one["result"]["items"][0]["confirm"] == "plan"
        read = await dispatch_verb("ask", door, op="fleet.city.layout", params={})
        assert read["ok"] is True and read["result"]["value"]["districts"]
        # A wrong verb is refused, not run.
        wrong = await dispatch_verb("act", door, op="fleet.city.layout", params={})
        assert wrong["ok"] is False and "code" in wrong["error"]
        params = {"edits": [{"pin": "building:one", "cell": "2:2"}], "base_version": 3}
        preview = await dispatch_verb(
            "write", door, op="fleet.city.edit_layer.put", params=params
        )
        assert preview["ok"] is True and preview["result"] is None
        plan = preview["meta"]["plan"]
        assert {"plan_ref", "expires_at_ms", "resubmit"} <= set(plan)
        again = plan["resubmit"]["arguments"]
        assert again["execute"] is True and again["plan_ref"] == plan["plan_ref"]
        done = await dispatch_verb("write", door, **again)
        assert done["ok"] is True and done["result"]["value"]["version"] == 4

    asyncio.run(run())
