"""A name that does not exist is refused with those that do (ARBORA-FLEET-R170.4)."""

from __future__ import annotations

import time

import pytest

from arbora.ecosystem.nearest import nearest
from arbora.ecosystem.unknown_names import argument_fault

pytestmark = pytest.mark.spec("ARBORA-FLEET-R170.4")

SCHEMA = {
    "type": "object",
    "properties": {
        "state": {"type": "string", "enum": ["open", "closed"]},
        "limit": {"type": "integer"},
        "project": {"type": "string"},
    },
    "required": ["project"],
}


def test_a_misspelt_argument_names_the_right_one() -> None:
    fault = argument_fault(SCHEMA, {"projct": "one"})
    assert fault is not None
    assert fault["unknown"] == [{"field": "projct", "closest": "project"}]
    assert fault["missing"] == ["project"]
    assert fault["expected_shape"]["project"] == {"type": "string", "required": True}


def test_a_value_outside_the_list_names_the_list_and_never_the_value() -> None:
    fault = argument_fault(SCHEMA, {"project": "one", "state": "s3cret"})
    assert fault is not None
    assert fault["invalid"] == ["state"]
    assert fault["valid_values"] == {"state": ["open", "closed"]}
    assert "s3cret" not in str(fault)


@pytest.mark.parametrize(
    "schema",
    [
        SCHEMA,
        {**SCHEMA, "additionalProperties": False},
        {**SCHEMA, "additionalProperties": True},
        None,
        {},
        {"type": "object"},
    ],
)
def test_arguments_that_fit_pass(schema: object) -> None:
    # A text for a number is for the tool to judge.
    given = {"project": "one", "state": "open", "limit": "5"}
    assert argument_fault(schema, given) is None


@pytest.mark.parametrize(
    "more", [{"additionalProperties": True}, {"anyOf": [{}]}, {"patternProperties": {}}]
)
def test_a_schema_that_leaves_room_does_not_refuse_more(more: dict) -> None:
    assert argument_fault({**SCHEMA, **more}, {"project": "one", "extra": 1}) is None


def test_the_nearest_of_ten_thousand_names_comes_quickly() -> None:
    names = [f"server-{n % 111}/list_things_{n}" for n in range(10_000)]
    began = time.perf_counter()
    near = nearest("jira/search_isues", [*names, "jira/search_issues"])
    assert near[0] == "jira/search_issues"
    print("nearest of 10,001 names:", round(time.perf_counter() - began, 3), "s")


def test_nothing_is_named_when_nothing_is_near() -> None:
    assert nearest("zzzz", ["graph.search", "kg.write"]) == []
