"""Every tool that arbora offers a run says what it takes (ARBORA-HOST-R047.3)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest

pytestmark = pytest.mark.spec("ARBORA-HOST-R047.3")
#: Any one of these says what a value can be.
_SAYS = ("type", "anyOf", "oneOf", "allOf", "$ref", "enum", "const")


def _is_typed(schema: Any) -> bool:
    return isinstance(schema, Mapping) and any(key in schema for key in _SAYS)


def undescribed(schema: Any, path: str = "", said: bool = False) -> Iterator[str]:
    """Each place of a schema where a model has to guess what belongs there."""
    if not _is_typed(schema):
        yield path or "the parameters"
        return
    said = said or bool(schema.get("description"))
    if schema.get("type") == "array" and "prefixItems" not in schema:
        yield from undescribed(schema.get("items"), f"{path}[]")
    if schema.get("type") == "object" and path and not said:
        yield from _unnamed(schema, path)
    yield from _within(schema, path, said)


def _unnamed(schema: Mapping[str, Any], path: str) -> Iterator[str]:
    """An object without named fields has to say where the model finds them."""
    if not schema.get("properties"):
        yield f"{path} names no field"


def _within(schema: Mapping[str, Any], path: str, said: bool) -> Iterator[str]:
    for group in ("properties", "$defs"):
        for name, part in schema.get(group, {}).items():
            yield from undescribed(part, f"{path}.{name}".lstrip("."))
    for group in ("anyOf", "oneOf", "allOf"):
        for part in schema.get(group, ()):
            yield from undescribed(part, path, said)


async def _call(*_call: Any) -> dict[str, Any]:
    return {}


def _ports() -> Any:
    from types import SimpleNamespace

    from arbora.api.mcp.verbs import VERBS, native_verb
    from arbora.mcp_server.harness_ports import build_host_ports
    from arbora.mcp_server.host_context import build_host_context

    host, projection = build_host_context(), SimpleNamespace()
    for name in VERBS:
        host.caches.tools.bind_verb(name, native_verb(name, projection))  # type: ignore[arg-type]
    return build_host_ports(host, multiplexer=None)


def _inner(toolset: Any) -> list[Any]:
    wrapped = getattr(toolset, "wrapped", None)
    return [*getattr(toolset, "toolsets", ()), *([] if wrapped is None else [wrapped])]


def _offered() -> dict[str, Any]:
    """The schema of each tool that arbora itself gives a run, by its name."""
    from arbora.api.ops.plan_fleet_toolset import fleet_toolset

    ports = _ports()
    names = sorted(ports.native_tool_names())
    found: dict[str, Any] = {}
    waiting = [
        ports.build_native_toolset(names, toolset_id="run-1"),
        fleet_toolset(_call),
    ]
    while waiting:
        each = waiting.pop()
        waiting += _inner(each)
        for name, tool in getattr(each, "tools", {}).items():
            found[name] = tool.function_schema.json_schema
    return found


def test_no_tool_of_a_run_leaves_a_parameter_open() -> None:
    from arbora.mcp_server.native_knowledge_tools import KNOWLEDGE_TOOL_NAMES

    offered = _offered()
    assert {"find", "ask", "act", "fleet_call", *KNOWLEDGE_TOOL_NAMES} <= set(offered)
    found = {name: sorted(set(undescribed(schema))) for name, schema in offered.items()}
    assert {name: places for name, places in found.items() if places} == {}


def test_each_parameter_of_an_intent_tool_says_what_it_is_for() -> None:
    for name in ("find", "act"):
        for field in _offered()[name]["properties"].values():
            assert field["description"]


@pytest.mark.parametrize(
    ("schema", "places"),
    [
        ({"type": "object", "properties": {"items": {}}}, ["items"]),
        ({"type": "object", "properties": {"a": {"type": "array"}}}, ["a[]"]),
        ({"type": "object", "properties": {"a": {"type": "object"}}}, 1),
        (
            {
                "type": "object",
                "properties": {
                    "a": {"description": "x", "anyOf": [{"type": "object"}]}
                },
            },
            [],
        ),
    ],
)
def test_the_check_finds_an_open_place(schema: Any, places: Any) -> None:
    found = list(undescribed(schema))
    assert (len(found) if isinstance(places, int) else found) == places
