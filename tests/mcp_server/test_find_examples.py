"""ARBORA-FLEET-R092.1: `find` returns a ready-to-copy example for every operation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from arbora.api.mcp.discovery import _fleet_descriptor, describe_op
from arbora.api.mcp.examples import (
    PLAN_REF_PLACEHOLDER,
    ExampleUnavailable,
    minimal_example,
)
from arbora.api.ops.registry_factory import get_registry


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_every_registered_op_example_validates_against_its_schema() -> None:
    checked = 0
    for op in get_registry():
        found = minimal_example(op)
        call = found["example"]
        assert call["tool"] == op.verb.value
        assert call["arguments"]["op"] == op.id
        params = call["arguments"]["params"]
        if isinstance(op.params, type) and issubclass(op.params, BaseModel):
            op.params.model_validate(params, extra="forbid")
            checked += 1
        else:
            assert params == {}
        execute = found.get("example_execute")
        if op.verb.value in {"write", "act", "manage"}:
            assert execute is not None
            assert execute["arguments"]["plan_ref"] == PLAN_REF_PLACEHOLDER
            assert execute["arguments"]["execute"] is True
            assert execute["arguments"]["params"] == params
        else:
            assert execute is None
    assert checked > 500


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_example_holds_exactly_the_required_fields_and_reaches_find() -> None:
    registry = get_registry()
    op = registry["memory.read"]
    described = describe_op(op)
    call = described["example"]
    assert call["tool"] == "ask" and call["arguments"]["op"] == "memory.read"
    assert set(call["arguments"]["params"]) == {"key"}
    assert "example_execute" not in described
    assert describe_op(registry["fleet.call"])["example_execute"]["tool"] == "act"


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_fleet_entry_example_goes_through_fleet_call_with_filled_arguments() -> None:
    entry = _fleet_descriptor(
        {
            "id": "tool:sql:query",
            "server": "sql-mcp",
            "name": "run_query",
            "input_schema": {
                "type": "object",
                "required": ["sql"],
                "properties": {"sql": {"type": "string"}, "limit": {"type": "integer"}},
            },
        }
    )
    params = entry["example"]["arguments"]["params"]
    assert entry["example"]["arguments"]["op"] == "fleet.call"
    assert params == {
        "server": "sql-mcp",
        "tool": "run_query",
        "arguments": {"sql": "example"},
    }
    assert entry["example_execute"]["arguments"]["plan_ref"] == PLAN_REF_PLACEHOLDER


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_a_schema_that_cannot_produce_a_valid_example_names_the_op() -> None:
    class Unsatisfiable(BaseModel):
        value: int

        @classmethod
        def model_json_schema(
            cls, *args: object, **kwargs: object
        ) -> dict[str, object]:
            return {
                "type": "object",
                "required": ["value"],
                "properties": {"value": {"type": "string"}},
            }

    class FakeOp:
        id = "demo.broken"
        params = Unsatisfiable

        verb = SimpleNamespace(value="ask")

    with pytest.raises(ExampleUnavailable) as raised:
        minimal_example(FakeOp)
    assert raised.value.code == "INVALID_ARGUMENT"
    assert "demo.broken" in str(raised.value)
