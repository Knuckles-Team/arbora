"""An answer is written as data; an unknown object is an error, not a line of text."""

from __future__ import annotations

import dataclasses
import datetime
import json
from types import MappingProxyType
from typing import Any

import pytest
from pydantic import BaseModel, Field, SecretStr

from arbora.core.answer_json import answer_default, written

pytestmark = pytest.mark.spec("ARBORA-HOST-R001.8")


class View(BaseModel):
    """A typed result as the engine client returns it."""

    path: list[str]


@dataclasses.dataclass
class Row:
    """A row of a result."""

    rank: int


@pytest.mark.parametrize(
    ("value", "data"),
    [
        (View(path=["a", "b"]), {"path": ["a", "b"]}),
        (Row(rank=1), {"rank": 1}),
        (MappingProxyType({"a": 1}), {"a": 1}),
        ({"b", "a"}, ["a", "b"]),
        (b"\x00", {"__bytes_b64__": "AA=="}),
        (datetime.date(2026, 1, 2), "2026-01-02"),
        (SecretStr("a-made-up-word"), "**********"),
    ],
)
def test_a_known_type_is_written_as_its_data(value: Any, data: Any) -> None:
    body = json.loads(json.dumps({"result": value}, default=answer_default))
    assert body == {"result": data}


def test_an_unknown_type_is_an_error_that_names_it() -> None:
    with pytest.raises(TypeError, match="Unknown"):
        json.dumps({"result": type("Unknown", (), {})()}, default=answer_default)


@dataclasses.dataclass
class Session:
    """A record with a value that its text leaves out."""

    name: str
    token: str = dataclasses.field(repr=False)


@dataclasses.dataclass(repr=False)
class Silent:
    """A record without any text form."""

    token: str


class Login(BaseModel):
    """A typed result with a value that its text leaves out."""

    token: str = Field(repr=False)


class Holder(BaseModel):
    """A typed result around others."""

    items: list[Any]


HIDDEN = "a-made-up-word"


@pytest.mark.parametrize(
    "value",
    [
        Session("a", HIDDEN),
        Silent(HIDDEN),
        Login(token=HIDDEN),
        Holder(items=[{"in": Login(token=HIDDEN)}]),
        Holder(items=[Session("a", HIDDEN)]),
        [Row(rank=1), {"in": Session("a", HIDDEN)}],
    ],
)
def test_an_object_with_a_hidden_field_is_an_error_without_its_value(
    value: Any,
) -> None:
    with pytest.raises(TypeError, match="keeps a field hidden") as refused:
        json.dumps({"result": value}, default=answer_default)
    assert HIDDEN not in str(refused.value)


def test_a_record_names_what_it_can_not_write() -> None:
    assert json.loads(written({"rows": [Row(rank=1)]})) == {"rows": [{"rank": 1}]}
    kept = written([Session("a", HIDDEN)])
    assert json.loads(kept) == {"not_written": "list"}


@pytest.mark.spec("ARBORA-RELEASE-R003.4.11")
def test_a_finished_step_with_an_unreadable_result_stays_finished() -> None:
    from arbora.api.ops.plan_fleet_steps import _kept_result

    assert _kept_result({"rows": [Row(rank=1)]}) == {"rows": [{"rank": 1}]}
    kept = _kept_result(Session("a", HIDDEN))
    assert (kept["carried_out"], kept["reason"]) == (True, "TypeError")
    assert HIDDEN not in str(kept)


@pytest.mark.spec("ARBORA-RELEASE-R003.4.11")
def test_a_finished_step_with_an_endless_result_stays_finished() -> None:
    from arbora.api.ops.plan_fleet_steps import _kept_result

    nested: list[Any] = []
    for _ in range(200_000):
        nested = [nested]
    assert _kept_result(nested)["reason"] == "RecursionError"
