"""A tool named ``cmd`` that does one fixed thing is judged by its pack (ARBORA-OPS-R867.24)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from medulla.generated.connector_pack import PackEntryKind

from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet import declarations, release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations, tools_without_program

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.24")

OWN = "studio"
PLAIN = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)


@pytest.fixture(autouse=True)
def proof(monkeypatch: pytest.MonkeyPatch) -> None:
    held = {OWN: "evidence:1"}
    monkeypatch.setattr(release_proof, "proven_evidence", lambda s: held.get(s, ""))
    monkeypatch.setattr(
        declarations, "entry_bytes", lambda _archive, entry: json.dumps(entry.body)
    )


def _pack(tool: str, arguments: Any) -> Any:
    schema = {"type": "object", "additionalProperties": True, "properties": arguments}
    body = {"effect": "write", "consequences": [], "input_schema": schema}
    entry = SimpleNamespace(kind=PackEntryKind.TOOL, name=tool, body=body)
    return SimpleNamespace(entries=[entry])


def _asks(
    tool: str, arguments: Any, sent: Any = None, *, server: str = OWN, **said: Any
) -> bool:
    """Whether a call asks, for a tool with these arguments in its accepted pack."""
    held = Declarations()
    facts = {
        "effects": {tool: "irreversible"},
        "stated": {tool: "write"},
        "consequences": {tool: ()},
        "plain": tools_without_program(_pack(tool, arguments)),
        "evidence": "evidence:1",
        **said,
    }
    declared = {"connector": server, "capabilities": []}
    held.take_over(server, deployed=object(), declaration=declared, **facts)
    calls = AskedCalls(lambda _server: "", held)
    effect = calls.judged(server, tool, PLAIN, sent or {})[0]
    found = calls.call_class(server, tool, Effect.WRITE, sent or {})
    assert (effect is Effect.DESTRUCTIVE) == (found.kind.value == "single")
    return effect is Effect.DESTRUCTIVE


WAIT = {"anyOf": [{"type": "boolean"}, {"type": "null"}], "description": "command"}


@pytest.mark.parametrize(
    ("tool", "arguments", "sent"),
    [
        ("photocraft_cmd_layer_merge", {"layers": {}}, {"layers": [1]}),
        ("photocraft_cmd_layer_merge", {"wait": WAIT}, {"wait": True}),
        ("wordcraft_cmd_home_subscript", {"description": {}}, {"description": "a"}),
        ("filmcraft_cmd_clip_move", {"timecode": {"type": "string"}}, {}),
        # A list that is closed holds no text of its own.
        ("gridcraft_cmd_sort", {"query": {"type": "string", "enum": ["a", "b"]}}, {}),
        # The name of another tool in a description says nothing about this argument.
        (
            "figcraft_cmd_page_add",
            {"document": {"description": "from run_command"}},
            {},
        ),
    ],
)
def test_a_fixed_command_that_states_a_plain_write_asks_nobody(
    tool: str, arguments: Any, sent: Any
) -> None:
    assert not _asks(tool, arguments, sent)


@pytest.mark.parametrize(
    ("tool", "arguments", "sent"),
    [
        # An argument that is carried out, by its name, by its description, or inside.
        ("effectcraft_cmd_prop_setExpression", {"expression": {}}, {}),
        ("cadcraft_cmd_eval_point", {"code": {"type": "string"}}, {}),
        ("gridcraft_cmd_table_set", {"value": {"description": "A formula"}}, {}),
        ("studio_cmd_open", {"with": {"type": "object", "properties": {"script": {}}}}, {}),
        ("studio_cmd_open", {"steps": {"items": {"properties": {"command": {}}}}}, {}),
        ("studio_cmd_open", {"x": {"anyOf": [{"properties": {"sqlText": {}}}]}}, {}),
        ("studio_cmd_open", {"text": {"type": ["string", "null"], "title": "a", "description": "macro"}}, {}),
        # The schema does not name it, but the call brings one.
        ("studio_cmd_open", {"path": {}}, {"path": "a", "opts": {"script": "x"}}),
        # A name that starts what others wrote, or that is general in another word.
        ("gridcraft_cmd_macro_run", {"name": {}}, {"name": "a"}),
        ("effectcraft_cmd_file_runScript", {"path": {}}, {"path": "a"}),
        ("figcraft_cmd_plugin_run", {"id": {}}, {}),
        ("figcraft_cmd_widget_click", {"id": {}}, {}),
        ("studio_run_cmd", {"id": {}}, {}),
        ("studio_cmd", {"id": {}}, {}),
    ],
)  # fmt: skip
def test_a_command_that_carries_something_out_goes_on_asking(
    tool: str, arguments: Any, sent: Any
) -> None:
    assert _asks(tool, arguments, sent)


@pytest.mark.parametrize(
    "said",
    [
        {"stated": {}},
        {"stated": {"photocraft_cmd_layer_merge": "destructive"}},
        {"consequences": {}},
        {"consequences": {"photocraft_cmd_layer_merge": ("publish",)}},
        {"plain": ()},
        {"evidence": "evidence:old"},
        {"server": "stranger"},
    ],
    ids=[
        "no statement",
        "destructive",
        "no list",
        "a consequence",
        "no readable schema",
        "no proof",
        "another server",
    ],
)
def test_only_a_proven_statement_of_the_pack_excuses_the_word(said: Any) -> None:
    assert _asks("photocraft_cmd_layer_merge", {}, **said)


def test_a_schema_that_nobody_can_read_counts_as_one_that_carries() -> None:
    deep: dict[str, Any] = {}
    for _ in range(20):
        deep = {"properties": {"a": deep}}
    assert _asks("studio_cmd_open", {"a": deep})
    assert _asks("studio_cmd_open", {"a": "text"})
    none = _pack("studio_cmd_open", {})
    none.entries[0].body.pop("input_schema")
    assert tools_without_program(none) == frozenset()
