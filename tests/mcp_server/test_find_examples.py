"""`find` returns a ready-to-copy minimal example for every operation (ARBORA-FLEET-R092.1)."""

from __future__ import annotations

import pytest

from arbora.api.mcp.discovery import _fleet_descriptor, describe_op
from arbora.api.mcp.examples import (
    PLAN_REF_PLACEHOLDER,
    engine_params_model,
    execute_example,
    minimal_example,
    params_model,
)
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import OpSpec, Surface


def _mcp_ops() -> list[OpSpec]:
    return [op for op in get_registry() if Surface.MCP in op.surfaces]


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_every_registered_op_example_validates_against_its_schema() -> None:
    ops = _mcp_ops()
    assert len(ops) > 1000
    engine = 0
    for op in ops:
        example = minimal_example(op)
        assert example["tool"] == op.verb.value
        assert example["arguments"]["op"] == str(op.id)
        model = params_model(op)
        if model is not None:
            model.model_validate(example["arguments"]["params"])
        engine += hasattr(op.params, "method")
    assert engine > 400  # the engine operations resolve through the generated models


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_engine_params_resolve_through_the_generated_request_models() -> None:
    resolved = engine_params_model("GetNodesByLabel")
    assert resolved is not None
    assert set(
        minimal_example(get_registry().get("eg.graph.GetNodesByLabel"))["arguments"][
            "params"
        ]
    ) == {
        "label",
        "limit",
    }
    assert engine_params_model("Ping") is None


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_write_ops_carry_the_resubmit_form_and_reads_do_not() -> None:
    registry = get_registry()
    write = next(op for op in registry if op.verb.value in {"write", "act", "manage"})
    read = next(op for op in registry if op.verb.value == "ask")
    described = describe_op(write)
    assert described["example"] == minimal_example(write)
    resubmit = described["example_execute"]
    assert resubmit["arguments"]["execute"] is True
    assert resubmit["arguments"]["plan_ref"] == PLAN_REF_PLACEHOLDER
    assert (
        resubmit["arguments"]["params"] == described["example"]["arguments"]["params"]
    )
    assert describe_op(read)["example_execute"] is None
    assert execute_example(minimal_example(read)) is None
    # The example is a copy: editing it leaves the next one untouched.
    described["example"]["arguments"]["params"]["x"] = 1
    assert "x" not in minimal_example(write)["arguments"]["params"]


@pytest.mark.spec("ARBORA-FLEET-R092.1")
def test_a_fleet_entry_carries_the_fleet_call_example() -> None:
    entry = _fleet_descriptor({"server": "bank", "tool": "list_accounts"})
    assert entry["example"] == {
        "tool": "act",
        "arguments": {
            "op": "fleet.call",
            "params": {"server": "bank", "tool": "list_accounts", "arguments": {}},
        },
    }
    assert entry["example_execute"]["arguments"]["execute"] is True
    assert _fleet_descriptor({"note": "x"})["example"] is None
