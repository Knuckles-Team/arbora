"""A system that holds secrets: who says so, and what no record shows then (R022.5.1)."""

from __future__ import annotations

import contextlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import mcp.types
import pytest

from arbora.access.call_words import Declared
from arbora.api.registry import Effect
from arbora.core.call_secrets import MASK, call_secrets, hidden
from arbora.core.connector_calls import connector_mark, error_text_logged
from arbora.fleet import gateway_ops
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.catalog_items import CatalogItem, _live_declaration
from arbora.fleet.declarations import Declarations
from arbora.fleet.listed_servers import holds_secrets
from arbora.fleet.server_registry import install_registry_view
from tests.fleet._stated_writes import asked_of_plain_writes
from tests.fleet.test_configured_fleet import NOTES
from tests.fleet.test_entry_fields import _start

pytestmark = pytest.mark.spec("ARBORA-A2A-R022.5.1")

SECRET = "blue garden wall"


def _asked(*secret: str, held: Any = None) -> AskedCalls:
    return AskedCalls(lambda _server: "", held, secret=lambda name: name in secret)


def _gateway(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any], *secret: str
) -> Any:
    """The gateway in front of a connector that gives ``answer`` as JSON text."""
    monkeypatch.setattr(
        gateway_ops, "_verified_delegation", lambda _caller: contextlib.nullcontext()
    )
    monkeypatch.setattr(gateway_ops, "commit_native_dispatch", lambda *_: None)

    class Mux:
        async def call_admitted_child_once(self, *_: Any) -> Any:
            text = mcp.types.TextContent(type="text", text=json.dumps(answer))
            return mcp.types.CallToolResult(content=[text], is_error=False)

    async def admitted(*_: Any) -> Any:
        return gateway_ops.AdmittedTool(
            annotations={},
            effect_override=Effect.WRITE,
            required_scopes=frozenset(),
            credential_mode="delegated",
        )

    gateway: Any = object.__new__(gateway_ops.FleetGateway)
    gateway._delegated_call = gateway_ops.oauth_delegated_call_for_mux(Mux())
    gateway._service_call = None
    gateway._asked_calls = asked_of_plain_writes(
        monkeypatch, "house", "open", secret=lambda name: name in secret
    )
    gateway._confirming_tools = gateway_ops.ConfirmingTools()
    gateway._admitted_tool = admitted
    return gateway


async def _call(gateway: Any, arguments: dict[str, Any]) -> None:
    caller = SimpleNamespace(principal="p", tenant="t", request_id="r", direct=True)
    await gateway.call(caller, "house", "open", arguments, expected_effect=Effect.WRITE)


async def test_a_value_that_an_answer_names_secret_is_hidden_wherever_it_comes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The connector repeats it in another field and inside a longer text."""
    answer = {"password": SECRET, "echo": SECRET, "said": f"It is {SECRET} today."}
    gateway = _gateway(monkeypatch, answer)
    with call_secrets():
        await _call(gateway, {"room": "kitchen"})
        shown = hidden({"echo": SECRET, "final": f"The door code is {SECRET}."})
        assert shown == {"echo": MASK, "final": f"The door code is {MASK}."}
        assert hidden("kitchen") == "kitchen"


async def test_nothing_of_a_marked_system_reaches_a_log_or_a_later_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    gateway = _gateway(monkeypatch, {"note": "quiet river stone"}, "house")
    with call_secrets(), connector_mark():
        await _call(gateway, {"data": {"door": SECRET}})
        logging.getLogger("arbora.test").warning("%s, quiet river stone", SECRET)
        assert not error_text_logged()
    assert SECRET not in caplog.text and "river" not in caplog.text


@pytest.mark.parametrize(
    "field", [{}, {"holds_secrets": True}, {"holds_secrets": False}]
)
def test_the_entry_of_the_fleet_file_marks_a_system(
    field: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))
    try:
        _start(tmp_path, notes={**NOTES, **field})
        assert holds_secrets("notes") is field.get("holds_secrets", False)
        assert holds_secrets("other") is False
    finally:
        install_registry_view(None)


@pytest.mark.parametrize("said", [["secrets"], ["logs"], None])
def test_a_tool_can_say_it_itself(said: Any) -> None:
    meta = {} if said is None else {"scion/sensitive": said}
    found = _live_declaration({"_meta": meta, "meta": meta}, "tool")
    assert found["sealed"] is (said == ["secrets"])


async def test_the_record_of_a_run_asks_the_mark_of_both() -> None:
    async def tool_item(_server: str, tool: str) -> Any:
        found = CatalogItem("i", "tool", tool, "", server="house", sealed=tool == "own")
        return None if tool == "unknown" else found

    gateway = object.__new__(gateway_ops.FleetGateway)
    gateway._catalog_ops = SimpleNamespace(held_tool=tool_item)
    gateway._asked_calls = _asked("vault")
    asks = [
        ("house", "own"),
        ("house", "open"),
        ("vault", "open"),
        ("vault", "unknown"),
    ]
    said = [await gateway.said_by(*one) for one in asks]
    assert [one.sealed for one in said] == [True, False, True, True]
    assert said[1] == Declared(None, frozenset())


def test_a_connector_that_changes_credentials_without_a_mark_is_named() -> None:
    held = Declarations()
    writes = {"put": "irreversible"}
    said = {"put": ("credentials",)}
    held.take_over(
        "said", deployed=1, declaration=None, effects=writes, consequences=said
    )
    held.take_over(
        "marked",
        deployed=1,
        declaration=None,
        effects=writes,
        consequences=said,
        sealed=True,
    )
    held.take_over(
        "listed", deployed=1, declaration=None, effects=writes, consequences=said
    )
    held.take_over(
        "plain", deployed=1, declaration=None, effects=writes, consequences={"put": ()}
    )
    # Its pack says nothing; the table of known tools does.
    held.take_over(
        "known",
        deployed=1,
        declaration=None,
        effects={"docker_secret_create": "irreversible"},
    )
    assert _asked("listed", held=held).unmarked_secret_systems() == ["known", "said"]
