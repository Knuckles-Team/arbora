"""ARBORA-FLEET-R092.4: a preview result states the exact resubmit call."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from arbora.api.invoke import invoke
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.mcp.verbs import MCPProjection, dispatch_verb
from arbora.api.policy.eunomia import PolicyGate
from arbora.observability.state import SubsystemWindows
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import FixtureJournal
from tests.fleet._city_support import services_with

OP = "fleet.city.edit_layer.put"
PARAMS = {"edits": [{"cell": "0:0", "pin": "a"}], "base_version": 0}


class _LayerPort:
    def __init__(self) -> None:
        self.puts: list[dict[str, Any]] = []

    async def put(self, **kwargs: Any) -> Any:
        self.puts.append({k: v for k, v in kwargs.items() if k != "context"})
        return {"version": 1, "actor": "someone"}


def _projection(port: _LayerPort) -> MCPProjection:
    services = replace(
        services_with({"city_edit_layer": port}),
        effects=FixtureJournal(),
        external_effect_operations=frozenset({OP}),
    )
    caller = make_verified_caller("fleet:control")
    return MCPProjection(
        services.registry,
        services,
        IntentResolver(),
        lambda: caller(),
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )


def _call(projection: MCPProjection, **kwargs: Any) -> dict[str, Any]:
    return asyncio.run(dispatch_verb("write", projection, **{"op": OP, **kwargs}))


@pytest.mark.spec("ARBORA-FLEET-R092.4")
def test_preview_resubmit_call_executes_unchanged() -> None:
    port = _LayerPort()
    projection = _projection(port)
    preview = _call(projection, params=PARAMS)
    assert preview["ok"] is True and port.puts == []
    plan = preview["meta"]["plan"]
    resubmit = plan["resubmit"]
    assert resubmit == {
        "tool": "write",
        "arguments": {
            "op": OP,
            "params": PARAMS,
            "plan_ref": plan["plan_ref"],
            "execute": True,
        },
    }
    assert isinstance(plan["expires_at_ms"], int) and plan["expires_at_ms"] > 0
    executed = _call(projection, **resubmit["arguments"])
    assert executed["ok"] is True, executed
    assert len(port.puts) == 1 and port.puts[0]["base_version"] == 0


@pytest.mark.spec("ARBORA-FLEET-R092.4")
def test_a_foreign_plan_ref_keeps_the_plan_mismatch_refusal() -> None:
    port = _LayerPort()
    projection = _projection(port)
    other = _call(projection, params={**PARAMS, "base_version": 5})
    foreign = other["meta"]["plan"]["plan_ref"]
    refused = _call(projection, params=PARAMS, plan_ref=foreign, execute=True)
    assert refused["ok"] is False
    assert refused["error"]["code"] == "PLAN_MISMATCH"
    assert port.puts == []
    assert refused["error"]["details"]["example"]["tool"] == "write"
