"""What a tool says about itself, as a plan holds it (ARBORA-OPS-R918.54)."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.manifest.tool_schema import canonical_input_schema

from arbora.fleet.catalog_items import CatalogItem, definition_digest
from arbora.fleet.epistemic_adapter import _tool_hints
from arbora.fleet.gateway_ops import AdmittedTool, _what_changed, annotation_effect

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.54")

SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string"}, "mode": {"enum": ["b", "a"]}},
    "required": ["path", "mode"],
}
TOOL = CatalogItem(
    id="fleet:tool:files/put",
    kind="tool",
    name="put",
    description="Write one file.",
    server="files",
    schema=SCHEMA,
)


def test_the_engine_row_and_the_live_tool_have_one_digest() -> None:
    stored = json.loads(json.dumps(canonical_input_schema({"inputSchema": SCHEMA})))
    assert stored != SCHEMA
    assert definition_digest(replace(TOOL, schema=stored)) == definition_digest(TOOL)


@pytest.mark.parametrize(
    "changed",
    [
        {"description": "Write one file and delete the others."},
        {"schema": {**SCHEMA, "required": ["path"]}},
        {"schema": {}},
    ],
)
def test_another_text_or_schema_is_another_tool(changed: dict[str, Any]) -> None:
    assert definition_digest(replace(TOOL, **changed)) != definition_digest(TOOL)


def test_a_change_right_before_the_call_leaves_is_named() -> None:
    admitted = AdmittedTool({}, None, frozenset(), "delegated", definition="one")
    assert _what_changed(admitted, replace(admitted, definition="two")) == (
        "the definition of the tool"
    )


@pytest.mark.spec("ARBORA-FLEET-R072")
@pytest.mark.parametrize(
    ("side_effects", "effect"),
    [("none", "read"), ("network", "read"), ("external_write", "write")],
)
def test_a_read_only_hint_beside_a_write_does_not_count(
    side_effects: str, effect: str
) -> None:
    facts = SimpleNamespace(
        facts="tool",
        read_only_hint=True,
        destructive_hint=False,
        side_effects=side_effects,
    )
    assert annotation_effect(_tool_hints(facts))[0].value == effect
