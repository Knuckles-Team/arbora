"""ARBORA-FLEET-R092.5: tool descriptions are length-bounded and example-led."""

from __future__ import annotations

import ast
import asyncio
import re
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP

from arbora.api.mcp.descriptions import (
    LEGACY_INSTRUCTIONS,
    SERVED_INSTRUCTIONS,
    TOOL_DESCRIPTION_MAX_CHARS,
)
from arbora.api.mcp.verbs import VERBS, make_verb, mcp_instructions
from arbora.api.ops.registry_factory import get_registry
from arbora.mcp_server.backing.tools.mcp_apps import register_mcp_apps_tools

_CALL = re.compile(r"(\w+)\(op='([^']+)', params=(\{[^)]*\})\)")
_VERB_FIRST = re.compile(r"^(Find|Read|Explain|Write|Run|Configure|Launch)\b")


def _served_listing() -> dict[str, str]:
    mcp = FastMCP("served")
    projection: Any = SimpleNamespace(registry=get_registry())
    for name in VERBS:
        mcp.add_tool(make_verb(name, projection))
    register_mcp_apps_tools(mcp)
    tools = asyncio.run(mcp.list_tools())
    return {tool.name: tool.description or "" for tool in tools}


@pytest.mark.spec("ARBORA-FLEET-R092.5")
def test_descriptions_fit_the_bound_and_lead_with_an_example() -> None:
    assert TOOL_DESCRIPTION_MAX_CHARS == 600
    listing = _served_listing()
    assert set(listing) == {
        *VERBS,
        "graph_task_progress_app",
        "graph_trace_waterfall_app",
    }
    for name, text in listing.items():
        assert 0 < len(text) <= TOOL_DESCRIPTION_MAX_CHARS, name
        first = text.split(". ")[0]
        assert _VERB_FIRST.match(first), (name, first)
        assert "Example: " in text, name
        if name in VERBS:
            assert "params" in text.split("Example: ", 1)[1], name
        if name in {"write", "act", "manage"}:
            assert text.count("resubmit") == 1 and "Preview first" in text, name
    for text in (SERVED_INSTRUCTIONS, LEGACY_INSTRUCTIONS):
        assert len(text) <= TOOL_DESCRIPTION_MAX_CHARS
    projection: Any = SimpleNamespace(registry=SimpleNamespace(digest="d" * 64))
    assert len(mcp_instructions(projection)) <= TOOL_DESCRIPTION_MAX_CHARS


@pytest.mark.spec("ARBORA-FLEET-R092.5")
def test_every_example_names_a_real_operation_with_valid_nested_params() -> None:
    registry = get_registry()
    seen = 0
    for text in _served_listing().values():
        for verb, op_id, raw in _CALL.findall(text):
            op: Any = registry[op_id]
            assert op.verb.value == verb
            op.params.model_validate(ast.literal_eval(raw), extra="forbid")
            seen += 1
    assert seen >= 4
