"""A secret below an argument that is given as one JSON text (ARBORA-OPS-R918.18)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.access import shown_arguments
from arbora.access.masked_rows import Masked
from arbora.access.shown_arguments import shown_plan_arguments

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.18")

MASK = "[REDACTED_SECRET]"
ID = "acct-ZETA"
AS_TEXT = json.dumps({"b": ID, "to": "bob"})
MASKED = json.dumps({"b": MASK, "to": "bob"})
WHOLE = f"{MASK} text"


def _rows(arguments: dict[str, Any], secret: str, *plain: str) -> dict[str, Any]:
    params = {"server": "s", "tool": "t", "arguments": arguments}
    text = shown_plan_arguments("fleet.call", params, {secret}, plain=plain, pays=True)
    rows = json.loads(text).items()
    return {name.removeprefix("arguments."): value for name, value in rows}


@pytest.mark.parametrize("plain", [(), ("a",)])
def test_the_secret_is_masked_and_the_rest_of_the_text_can_be_read(
    plain: tuple[str, ...],
) -> None:
    assert _rows({"a": AS_TEXT}, "a.b", *plain)["a"] == MASKED
    assert _rows({"a": [AS_TEXT]}, "a.b", *plain)["a[0]"] == MASKED
    assert _rows({"a": {"c": AS_TEXT}}, "a.c.b", *plain)["a.c"] == MASKED
    assert _rows({"params_json": AS_TEXT}, "b", *plain)["params_json"] == MASKED
    # The same text beside it is hidden too, like any other secret.
    assert _rows({"a": AS_TEXT, "to": ID}, "a.b", *plain)["to"] == WHOLE


@pytest.mark.parametrize(
    "text",
    [
        '{"b": "\\u0061cct-ZETA"}',
        '{"b": "acct-ZETA", "b": "x"}',
        "{b: acct-ZETA}",
        "b=acct-ZETA",
        '{"b": 7}',
        '{"b": false}',
        '{"b": {"c": "acct-ZETA"}}',
        json.dumps(AS_TEXT),
        '{"b": ' + "[" * 65 + '"acct-ZETA"' + "]" * 65 + "}",
        "[" * 100_000,
        json.dumps([{"b": "x1"}, {"b": ID}]),
    ],
    ids=[
        "escaped",
        "twice",
        "no json",
        "words",
        "number",
        "no",
        "group",
        "quoted",
        "deep",
        "too deep to parse",
        "too short to find",
    ],
)
def test_a_text_in_which_the_secret_could_stay_is_masked_whole(text: str) -> None:
    assert _rows({"a": text, "to": "bob"}, "a.b")["a"] == WHOLE


@pytest.mark.parametrize("text", ['{"b": "\\u0061cct-ZETA"}', "{b: acct-ZETA}"])
def test_the_whole_body_as_one_text_hides_its_secret_as_well(text: str) -> None:
    assert _rows({"params_json": text}, "b")["params_json"] == WHOLE


def test_a_text_inside_the_text_is_not_opened_for_a_secret() -> None:
    twice = json.dumps({"b": json.dumps({"c": ID})})
    assert _rows({"a": twice}, "a.b.c")["a"] == json.dumps({"b": MASK})


@pytest.mark.parametrize("text", ["{}", '{"to": "bob"}', '{"b": null}', " "])
def test_a_text_without_that_secret_is_shown(text: str) -> None:
    assert _rows({"a": text}, "a.b")["a"] == text


@pytest.mark.spec("ARBORA-OPS-R918.18.1")
def test_an_argument_with_a_secret_below_it_is_no_identifier() -> None:
    assert _rows({"a_token": AS_TEXT}, "a_token.b", "a_token")["a_token"] == WHOLE
    assert _rows({"a_token": "w-7"}, "ab.c", "a_token")["a_token"] == "w-7"
    assert _rows({"a_token": "w-7"}, "a_tokens.c", "a_token")["a_token"] == "w-7"


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_no_more_values_are_read_than_an_item_can_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = []
    shown = Masked.shown

    def counted(self: Masked, row: Any) -> Any:
        read.append(row.name)
        return shown(self, row)

    monkeypatch.setattr(Masked, "shown", counted)
    given = {f"p{i:03}": "ab " * 2_700 for i in range(256)} | {"big": "x" * 8_192}
    rows = _rows(given, "z")
    many = shown_arguments._MOST_TRIED + shown_arguments._ORDINARY.rows
    assert len(read) <= shown_arguments.MOST_SHOWN // 8_100 + 1 + many
    assert '"arguments.big" with 8192 characters' in rows["..."]


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_an_argument_that_looks_like_another_one_is_told_as_missing() -> None:
    """Else one value stands in the place of the other and nobody sees it."""
    rows = _rows({"to\u200b": "bob", "to\\u200b": "eve"}, "z")
    assert rows["..."] == "1 more"


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_the_largest_argument_is_one_that_can_be_read() -> None:
    given = {f"p{i}": "\u00e9" * 8_000 for i in range(4)} | {"key": "s" * 9_000}
    assert '"arguments.p0" with 8000 characters' in _rows(given, "key")["..."]
