"""Tool descriptions are length-bounded and example-led (ARBORA-FLEET-R092.5)."""

from __future__ import annotations

import json
import re

import pytest

from arbora.api.mcp.descriptions import (
    DESCRIPTIONS,
    INSTRUCTIONS_MAX_CHARS,
    INTENT_EXAMPLES,
    LAUNCHER_EXAMPLES,
    PREVIEW_SENTENCE,
    TOOL_DESCRIPTION_MAX_CHARS,
    instructions,
)
from arbora.api.mcp.examples import params_model
from arbora.api.mcp.verbs import VERBS, MCPProjection, make_verb
from arbora.api.ops.registry_factory import get_registry

_CALL = re.compile(r"Example: (\w+)\((\{.*\})\)\.")


@pytest.mark.spec("ARBORA-FLEET-R092")
@pytest.mark.spec("ARBORA-FLEET-R092.5")
def test_descriptions_fit_the_bound_and_lead_with_an_example() -> None:
    assert TOOL_DESCRIPTION_MAX_CHARS == 600
    assert set(DESCRIPTIONS) == {*VERBS, *LAUNCHER_EXAMPLES}
    for tool, text in DESCRIPTIONS.items():
        assert len(text) <= TOOL_DESCRIPTION_MAX_CHARS, tool
        opening = text.split(" Example:")[0]
        assert opening.endswith(".") and opening.count(". ") == 0, tool
        match = _CALL.search(text)
        assert match and match.group(1) == tool, tool
        json.loads(match.group(2))
        assert (PREVIEW_SENTENCE in text) == (tool in {"write", "act", "manage"}), tool
    assert len(instructions("sha256:" + "0" * 64)) <= INSTRUCTIONS_MAX_CHARS


@pytest.mark.spec("ARBORA-FLEET-R092.5")
def test_each_example_names_a_real_op_of_its_own_verb_and_validates() -> None:
    registry = get_registry()
    for tool, (_opening, arguments) in INTENT_EXAMPLES.items():
        op_id = arguments.get("op")
        if op_id is None:
            assert tool == "find" and arguments["intent"]
            continue
        op = registry.get(op_id)
        assert op is not None, op_id
        assert op.verb.value == tool or op_id == "fleet.call", op_id
        model = params_model(op)
        assert model is not None
        model.model_validate(arguments["params"])


@pytest.mark.spec("ARBORA-FLEET-R092.5")
def test_the_served_tool_listing_carries_the_bounded_descriptions() -> None:
    projection = MCPProjection(
        registry=get_registry(),
        services=None,
        resolver=None,
        caller_for_request=lambda: None,
        policy_gate=None,
        invoke=None,  # type: ignore[arg-type]
        windows=None,  # type: ignore[arg-type]
    )
    for name in VERBS:
        tool = make_verb(name, projection)
        assert tool.description == DESCRIPTIONS[name]
        assert len(tool.description) <= TOOL_DESCRIPTION_MAX_CHARS
