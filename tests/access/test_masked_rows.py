"""Only what a person reads is masked, whatever the size of the request (ARBORA-OPS-R918.18)."""

from __future__ import annotations

import json
import sys
import time
from typing import Any

import pytest

from arbora.access.masked_rows import Masked, Row, in_plain_signs
from arbora.access.shown_arguments import shown_arguments, shown_plan_arguments
from arbora.api.invoke.plan import bind_plan, bound_plan
from arbora.api.ops.approval_content import call_of
from tests.access.test_shown_arguments import CALLER
from tests.api.test_readable_payment import _Tool

pytestmark = [
    pytest.mark.spec("ARBORA-OPS-R918.18"),
    # A search whose work grows with the square of a text would run for hours.
    pytest.mark.timeout(30),
]

SECRET = "hunter2-correct-horse"  # sanitizer:ignore - synthetic
MASK = "[REDACTED_SECRET]"
#: The first line of a key file, with signs behind it that are no key.
_LINE = "-" * 5
KEY = f"{_LINE}BEGIN PRIVATE {'KEY'}{_LINE}\n" + "A" * 20_000


def _rows(arguments: dict[str, Any], *declared: str) -> dict[str, Any]:
    params = {"server": "s", "tool": "t", "arguments": arguments}
    rows = json.loads(shown_plan_arguments("fleet.call", params, set(declared)))
    return {name.removeprefix("arguments."): value for name, value in rows.items()}


@pytest.mark.parametrize(
    ("arguments", "declared", "name", "shown"),
    [
        ({"a": {"password": {"x": "1", "y": "2"}}}, (), "a.password", "group of values"),
        ({"token": ["ab", "cd"]}, (), "token", "list"),
        ({"a": [{"pin_text": [1, 2]}]}, ("a.pin_text",), "a[0].pin_text", "list"),
        ({"flag": True}, ("flag",), "flag", "yes or no"),
        ({"headers": [{"name": "api_key", "value": "x1"}]}, (), "headers[0].value", "text"),
        ({"h": {"value": {"b": "x"}, "key": "password"}}, (), "h.value", "group of values"),
        ({"h": {"value": "x", "key": "p" * 1_001}}, (), "h.value", "text"),
    ],
)  # fmt: skip
def test_one_mask_stands_for_the_whole_secret(
    arguments: dict[str, Any], declared: tuple[str, ...], name: str, shown: str
) -> None:
    assert _rows(arguments, *declared)[name] == f"{MASK} {shown}"


def test_a_value_is_masked_alone_as_it_is_masked_among_the_others() -> None:
    arguments = {
        "to": SECRET,
        "text": f"use {SECRET} now",
        "body": {"auth": {"token_text": SECRET}, "list": [f"x{SECRET}", 5, None, True]},
        "url": f"https://ann:{SECRET}@files.example/x?token={SECRET}",
        "empty": {},
        "none": [],
        SECRET: "a key can hold it too",
    }
    whole = shown_arguments(arguments, ["body.auth.token_text"])
    rows = _rows(arguments, "body.auth.token_text")
    assert SECRET not in json.dumps(rows)
    assert rows["to"] == f"{MASK} text"
    assert rows["text"] == whole["text"]
    assert rows["url"] == whole["url"]
    listed = [rows[f"body.list[{i}]"] for i in range(4)]
    assert listed == whole["body"]["list"]
    assert (rows["empty"], rows["none"]) == ({}, [])


@pytest.mark.parametrize(
    "text",
    [
        f"{SECRET} " * 2_000,
        KEY,
        f'password="{SECRET} and {"more " * 4_000}"',
        f"{'x' * 480} {SECRET}{'y' * 20_000}",
    ],
)
def test_a_long_text_shows_no_secret_at_its_cut(text: str) -> None:
    shown = _rows({"text": text, "pin_text": SECRET}, "pin_text")["text"]
    assert SECRET not in shown and "AAAA" not in shown and "more more" not in shown
    assert shown.endswith("more characters not shown]")


def test_more_secrets_than_arbora_reads_hide_every_value() -> None:
    rows = _rows({"to": "bob", "keys": [f"k{i}" for i in range(300)]}, "keys")
    assert set(rows.values()) - {"s", "t"} <= {"[NOT_SHOWN]", rows["..."]}
    assert rows["to"] == "[NOT_SHOWN]"


@pytest.mark.parametrize("declared", [("password",), ()])
def test_no_number_of_hidden_values_pushes_out_what_can_be_read(
    declared: tuple[str, ...],
) -> None:
    hidden = {f"a{i}": i for i in range(200)}
    rows = _rows({"password": hidden, "to": "bob"}, *declared)
    assert (rows["to"], rows["password"]) == ("bob", f"{MASK} group of values")


def test_a_secret_longer_than_what_is_read_is_found_whole() -> None:
    long = "ab " * 3_000
    rows = _rows({"text": f"{long}tail", "pin_text": long}, "pin_text")
    assert rows["text"] == f"{MASK}tail"


def test_a_long_secret_by_its_name_is_one_mask() -> None:
    assert _rows({"password": "ab" * 5_000})["password"] == f"{MASK} text"


def test_a_value_below_a_masked_group_shows_the_mask_of_the_group() -> None:
    whole = Masked({"password": ["ab"]})
    row = Row("password[0]", ("password", 0), "ab")
    assert whole.shown(row) == (("password",), MASK, False)


@pytest.mark.spec("ARBORA-OPS-R918.51")
def test_a_sign_that_nobody_sees_is_written_out() -> None:
    assert in_plain_signs("Müller 5 €\u202e\u200b\n\U000e0041") == (
        "Müller 5 €\\u202e\\u200b\\n\\udb40\\udc41"
    )
    rows = _rows({"to\u200b": "bob\u202e", "at": {"x\u2066": ["\x1b[2J"]}})
    assert rows["to\\u200b"] == "bob\\u202e"
    assert rows["at.x\\u2066[0]"] == "\\u001b[2J"


@pytest.mark.spec("ARBORA-OPS-R918.51")
@pytest.mark.parametrize(
    "sign", ["\u3164", "\u115f", "\u1160", "\uffa0", "\u2800", "\ufe0f", "\U000e0100"]
)
def test_a_letter_that_draws_nothing_is_written_out(sign: str) -> None:
    assert sign.isprintable()
    shown = in_plain_signs(f"Bob{sign} \u00c9mile \u5c71")
    assert shown == f"Bob{json.dumps(sign)[1:-1]} \u00c9mile \u5c71"


def test_an_emoji_keeps_its_colour_where_nobody_is_named() -> None:
    heart = "I \u2764\ufe0f it"
    written = "I \u2764\\ufe0f it"
    given = {"text": heart, "to": heart, "note": "Bob\ufe0f 1\ufe0f", heart: "x"}
    rows = _rows(given)
    assert (rows["text"], rows["to"]) == (heart, written)
    assert rows["note"] == "Bob\\ufe0f 1\\ufe0f" and rows[written] == "x"
    call = call_of({"op_id": "o", "pays": "", "arguments": json.dumps(given)})
    assert (call.arguments["text"], call.arguments["to"]) == (heart, written)


def test_an_action_shows_its_values_without_such_signs() -> None:
    values = json.dumps({"to\u200b": "bob\u202e", "deep": {"a": ["x\u2066", 5]}})
    grant = {"kind": "pay\u200b", "target": "bank\u202e", "params_json": values}
    call = call_of(grant)
    assert (call.name, call.target) == ("pay\\u200b", "bank\\u202e")
    assert call.arguments == {"to\\u200b": "bob\\u202e", "deep": {"a": ["x\\u2066", 5]}}


class _StepsHere:
    """Counts what this thread does: each call of a function, written in Python or not."""

    def __init__(self) -> None:
        self.count = 0

    def _step(self, _frame: Any, event: str, _arg: Any) -> None:
        self.count += event in {"call", "c_call"}

    def __enter__(self) -> _StepsHere:
        sys.setprofile(self._step)
        return self

    def __exit__(self, *_fault: object) -> None:
        sys.setprofile(None)


def _long(part: int) -> dict[str, dict[str, Any]]:
    """Long arguments of each kind, and the same kinds with one ``part`` of the size."""
    return {
        "one text": {"text": "pay the bill " * (80_000 // part)},
        "many texts": {"x": ["ab"] * (250_000 // part)},
        "many names": {f"k{i}": "v" for i in range(120_000 // part)},
        "signs of an address": {"text": "a@" * (500_000 // part)},
    }


def _asked_with(arguments: dict[str, Any]) -> dict[str, Any]:
    return {"server": "s", "tool": "t", "arguments": arguments}


SECRETS = [frozenset({"api_key"}), None]


@pytest.mark.parametrize("kind", _long(1_000))
@pytest.mark.parametrize("declared", SECRETS)
async def test_long_arguments_are_not_read_where_everybody_waits(
    kind: str, declared: frozenset[str] | None
) -> None:
    """The serving loop does a few steps; to read the arguments takes many thousands."""
    params = _asked_with(_long(1)[kind])
    with _StepsHere() as steps:
        await bound_plan(_Tool(declared), params, CALLER, "g")
    assert steps.count < 500


def _work_of(arguments: dict[str, Any], declared: frozenset[str] | None) -> float:
    """The time that this thread computes; the time that it waits does not count."""
    began = time.thread_time()
    bind_plan(_Tool(declared), _asked_with(arguments), CALLER, "g")
    return time.thread_time() - began


@pytest.mark.parametrize("kind", _long(1_000))
@pytest.mark.parametrize("declared", SECRETS)
def test_four_times_the_arguments_are_about_four_times_the_work(
    kind: str, declared: frozenset[str] | None
) -> None:
    """Work that grew with the square of the size would be sixteen times as much."""
    small, long = _long(4)[kind], _long(1)[kind]
    before = _work_of(small, declared)
    work = _work_of(long, declared)
    after = _work_of(small, declared)
    assert work < 8 * max(before, after)
