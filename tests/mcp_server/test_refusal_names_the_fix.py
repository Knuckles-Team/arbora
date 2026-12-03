"""ARBORA-FLEET-R092.2: a refusal names the exact fix."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

import pytest
from fastmcp.tools import FunctionTool
from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke import invoke
from arbora.api.invoke.refusal_fix import fix_details
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.mcp.verbs import MCPProjection, dispatch_verb, make_verb
from arbora.api.ops._common import build_read_op
from arbora.api.policy.eunomia import PolicyGate
from arbora.api.registry import Registry
from arbora.observability.state import SubsystemWindows
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import setup_services


class _Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    mode: Literal["fast", "safe"]


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1)
    target: _Target
    limit: int = 5


class _Result(BaseModel):
    ok: bool = True


OP = build_read_op(
    op_id="demo.fix",
    summary="Demonstrate the fix details",
    examples=("show the fix",),
    params=_Params,
    result=_Result,
    handler="arbora.api.ops.fleet_city.handle_city_rules",
    scope="demo:read",
)


def _projection() -> MCPProjection:
    services, *_ = setup_services(registry=Registry([OP]), effects=None)
    caller = make_verified_caller("demo:read")
    return MCPProjection(
        services.registry,
        services,
        IntentResolver(),
        lambda: caller(),
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )


def _ask(**kwargs: Any) -> dict[str, Any]:
    return asyncio.run(dispatch_verb("ask", _projection(), op="demo.fix", **kwargs))


@pytest.mark.spec("ARBORA-FLEET-R092.2")
def test_missing_misplaced_and_enum_refusals_carry_the_fix() -> None:
    refused = _ask(params={"labl": "x", "target": {"name": "n", "mode": "slow"}})
    assert refused["ok"] is False and refused["error"]["code"] == "INVALID_ARGUMENT"
    details = refused["error"]["details"]
    assert details["missing"] == ["label"]
    assert details["unknown"] == [{"field": "labl", "closest": "label"}]
    assert details["valid_values"] == {"target.mode": ["fast", "safe"]}
    shape = {row["field"]: row for row in details["expected_shape"]}
    assert shape["label"] == {"field": "label", "type": "string", "required": True}
    assert shape["limit"]["required"] is False
    assert [row["field"] for row in shape["target"]["fields"]] == ["name", "mode"]
    example = details["example"]
    assert example["tool"] == "ask" and example["arguments"]["op"] == "demo.fix"
    assert set(example["arguments"]["params"]) == {"label", "target"}
    assert "slow" not in str(details)


@pytest.mark.spec("ARBORA-FLEET-R092.2")
def test_op_fields_beside_params_are_refused_with_the_corrected_call() -> None:
    projection = _projection()
    tool = make_verb("ask", projection)
    assert isinstance(tool, FunctionTool)
    result = asyncio.run(tool.run({"op": "demo.fix", "label": "x"}))
    refused = result.structured_content
    assert refused is not None
    assert refused["ok"] is False and refused["error"]["code"] == "INVALID_ARGUMENT"
    details = refused["error"]["details"]
    assert details["misplaced"] == ["label"]
    corrected = details["example"]["arguments"]
    assert corrected["op"] == "demo.fix" and set(corrected["params"]) == {"label"}


@pytest.mark.spec("ARBORA-FLEET-R092.2")
def test_a_scope_refusal_names_the_example_and_adds_no_code() -> None:
    services, *_ = setup_services(registry=Registry([OP]), effects=None)
    caller = make_verified_caller("other:scope")
    projection = MCPProjection(
        services.registry,
        services,
        IntentResolver(),
        lambda: caller(),
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )
    refused = asyncio.run(
        dispatch_verb(
            "ask",
            projection,
            op="demo.fix",
            params={"label": "x", "target": {"name": "n", "mode": "fast"}},
        )
    )
    assert refused["error"]["code"] == "SCOPE_REQUIRED"
    assert refused["error"]["details"]["example"]["arguments"]["op"] == "demo.fix"


@pytest.mark.spec("ARBORA-FLEET-R092.2")
def test_fix_details_for_an_engine_validated_schema_carries_only_the_example() -> None:
    from arbora.api.registry import eg_method_ref

    engine_op = OP.model_copy(
        update={"params": eg_method_ref("GetNodesByLabel", "request")}
    )
    details = fix_details(engine_op, {"label": "x"})
    assert set(details) == {"example"}
