"""What the record of a run shows of a call (ARBORA-A2A-R022.5)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from arbora.access.call_words import (
    NOTHING_SAID,
    Declared,
    learn_answer,
    learn_call,
    shown_call,
)
from arbora.core.call_secrets import MASK, call_secrets, hidden

pytestmark = pytest.mark.spec("ARBORA-A2A-R022.5")

SECRET = "blue garden wall"


def _call(arguments: Any, **beside: Any) -> dict[str, Any]:
    params = {"server": "house", "tool": "open", "arguments": arguments}
    return {"op": "fleet.call", "params": params, **beside}


def _shown(
    arguments: Any, said: Declared | Exception = NOTHING_SAID, tool: str = "act"
) -> tuple[str, str, str]:
    """The shown call, what stands for its answer, and a later text of the run."""

    async def ask(_server: str, _tool: str) -> Declared:
        if isinstance(said, Exception):
            raise said
        return said

    async def scenario() -> tuple[str, str, str]:
        with call_secrets():
            shown = await shown_call(tool, arguments, ask)
            return json.dumps(shown.arguments), shown.instead, hidden(f"now {SECRET}")

    return asyncio.run(scenario())


@pytest.mark.parametrize("as_text", [False, True])
@pytest.mark.parametrize(
    ("path", "arguments"),
    [
        ("pin_value", {"pin_value": SECRET, "room": "kitchen"}),
        ("door.pin_value", {"door": {"pin_value": SECRET}, "room": "kitchen"}),
        ("doors.pin_value", {"doors": [{"pin_value": SECRET}], "room": "kitchen"}),
    ],
)
def test_a_declared_secret_is_hidden_at_every_depth(
    path: str, arguments: dict[str, Any], as_text: bool
) -> None:
    call: Any = _call(arguments)
    said = Declared(frozenset({path}))
    shown, answer, later = _shown(json.dumps(call) if as_text else call, said)
    assert SECRET not in shown and "kitchen" in shown and "pin_value" in shown
    assert answer == "" and later == f"now {MASK}"


@pytest.mark.parametrize("said", [NOTHING_SAID, RuntimeError("the catalog is away")])
def test_without_a_declaration_only_names_are_shown(said: Any) -> None:
    shown, _, later = _shown(_call({"pin_value": SECRET, "room": "kitchen"}), said)
    assert "pin_value" in shown and "room" in shown
    assert SECRET not in shown and "kitchen" not in shown
    assert later == f"now {SECRET}"  # nobody said that it is one


def test_a_name_that_says_secret_is_enough_without_a_declaration() -> None:
    shown, _, later = _shown(_call({"login": {"password": SECRET}}))
    assert SECRET not in shown and later == f"now {MASK}"
    _, _, later = _shown(_call({"vars": [{"name": "DB_PASSWORD", "value": SECRET}]}))
    assert later == f"now {MASK}"


def test_a_plain_argument_is_no_secret_whatever_it_is_called() -> None:
    said = Declared(frozenset(), frozenset({"password_id"}))
    shown, _, later = _shown(_call({"password_id": SECRET}), said)
    assert SECRET in shown and later == f"now {SECRET}"


def test_the_answer_of_a_tool_that_makes_a_secret_is_not_shown() -> None:
    _, answer, _ = _shown(_call({}), Declared(frozenset(), mints=True))
    assert "new secret" in answer


@pytest.mark.parametrize("arguments", ["{no json", [SECRET], SECRET, {"code": SECRET}])
def test_a_call_that_is_no_intent_shows_names_at_most(arguments: Any) -> None:
    shown, _, _ = _shown(arguments, tool="run_code")
    assert SECRET not in shown


def test_a_name_beside_the_parameters_shows_no_value() -> None:
    call = _call({}, plan_ref="plan:1", execute=True, parms={"code": SECRET})
    shown = json.loads(_shown(call)[0])
    assert (shown["plan_ref"], shown["execute"]) == ("plan:1", True)
    assert shown["parms"] == {"code": "[NOT_SHOWN]"}


def _after(answer: Any, later: Any, said: Declared = NOTHING_SAID) -> Any:
    """``later`` as a record holds it once the run has read ``answer``."""
    with call_secrets():
        learn_answer(answer, said)
        return hidden(later)


@pytest.mark.parametrize(
    "answer",
    [
        {"login": {"password": SECRET}, "echo": "x"},
        {"content": [{"type": "text", "text": json.dumps({"api_key": SECRET})}]},
        {"env": [{"name": "DB_PASSWORD", "value": SECRET}]},
    ],
)
def test_a_secret_field_of_an_answer_is_known_from_then_on(answer: Any) -> None:
    later = {"note": SECRET, "text": f"I used {SECRET} for the door."}
    assert _after(answer, later) == {
        "note": MASK,
        "text": f"I used {MASK} for the door.",
    }


def test_an_ordinary_word_of_an_answer_is_not_hidden() -> None:
    answer = {"token": "none", "tokens": 1234, "password": True, "said": "a long text"}
    later = "none of 1234 and a long text"
    assert _after(answer, later) == later


@pytest.mark.spec("ARBORA-A2A-R022.5.1")
def test_nothing_of_a_system_that_holds_secrets_is_shown() -> None:
    said = Declared(None, sealed=True)
    call = _call({"data": {"door": SECRET}, "path": "kitchen/door"})
    shown, answer, later = _shown(call, said)
    assert SECRET not in shown and "kitchen" not in shown and "data" not in shown
    assert "This system holds secrets" in shown and '"tool": "open"' in shown
    assert "This system holds secrets" in answer and later == f"now {MASK}"
    held = {"items": [{"note": "quiet river stone"}]}
    assert _after(held, "it is quiet river stone", said) == f"it is {MASK}"


@pytest.mark.spec("ARBORA-A2A-R022.5.1")
def test_a_resource_of_such_a_system_is_not_shown_either() -> None:
    params = {"server": "house", "uri": "house://door"}
    call = {"op": "fleet.resources.read", "params": params}
    shown, answer, _ = _shown(call, Declared(None, sealed=True), "ask")
    assert "house://door" not in shown and "This system holds secrets" in answer
    shown, answer, _ = _shown(call, NOTHING_SAID, "ask")
    assert answer == ""


@pytest.mark.spec("ARBORA-A2A-R022.5.1")
def test_an_identifier_that_the_pack_names_stays_readable() -> None:
    said = Declared(frozenset(), frozenset({"path"}), sealed=True)
    with call_secrets():
        call = {"arguments": {"path": "kitchen/door", "data": {"door": SECRET}}}
        learn_call("fleet.call", call, said)
        assert hidden(f"kitchen/door {SECRET}") == f"kitchen/door {MASK}"
