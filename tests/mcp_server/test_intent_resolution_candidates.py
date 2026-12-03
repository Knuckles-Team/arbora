"""ARBORA-FLEET-R092.3: an intent resolves to one operation or ranks candidates."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from pydantic import BaseModel

from arbora.api.invoke import invoke
from arbora.api.mcp.resolve import INTENT_MARGIN, IntentResolver
from arbora.api.mcp.verbs import MCPProjection, dispatch_verb
from arbora.api.ops._common import build_read_op
from arbora.api.policy.eunomia import PolicyGate
from arbora.api.registry import Registry
from arbora.observability.state import SubsystemWindows
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import FixtureJournal
from tests.fleet._city_support import services_with


class _Params(BaseModel):
    pass


class _Result(BaseModel):
    ok: bool = True


def _op(op_id: str, summary: str, example: str) -> Any:
    return build_read_op(
        op_id=op_id,
        summary=summary,
        examples=(example,),
        params=_Params,
        result=_Result,
        handler="arbora.api.ops.fleet_city.handle_city_rules",
        scope="demo:read",
    )


READS = (
    _op("demo.zebra", "Count zebra herds on the plain", "count zebra herds"),
    _op("demo.lion", "Count lion prides on the plain", "count lion prides"),
    _op("demo.walrus", "Measure walrus colony depth", "measure walrus depth"),
)


def _projection(services: Any, scope: str) -> MCPProjection:
    caller = make_verified_caller(scope)
    return MCPProjection(
        services.registry,
        services,
        IntentResolver(),
        lambda: caller(effective_scopes=frozenset({scope, "mcp:discover"})),
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )


class _RulesPort:
    async def rules(self, **kwargs: Any) -> Any:
        return {"registry": [], "growth_rules": [], "seed": None}


def _read(intent: str) -> dict[str, Any]:
    port = _RulesPort()
    services = replace(
        services_with({"city_rules": port}),
        registry=Registry(READS),
        native_idempotency={},
    )
    projection = _projection(services, "demo:read")
    return asyncio.run(dispatch_verb("ask", projection, intent=intent))


@pytest.mark.spec("ARBORA-FLEET-R092.3")
def test_clear_intent_resolves_and_ambiguous_intent_ranks_with_examples() -> None:
    assert INTENT_MARGIN == 0.25
    resolved = _read("measure the walrus depth")
    assert resolved["meta"]["resolved_op"] == "demo.walrus", resolved

    ranked = _read("count the plain herds and prides")
    assert ranked["ok"] is True
    result = ranked["result"]
    assert result["resolved_op"] is None and result["executed"] is False
    rows = result["candidates"]
    assert 2 <= len(rows) <= 5
    assert {row["op"] for row in rows} == {"demo.zebra", "demo.lion"}
    for row in rows:
        assert set(row) == {"op", "score", "summary", "example"}
        assert row["example"]["arguments"]["op"] == row["op"]
    scores = [row["score"] for row in rows]
    assert scores == sorted(scores, reverse=True)


@pytest.mark.spec("ARBORA-FLEET-R092.3")
def test_a_write_intent_never_executes_on_resolution() -> None:
    class Port:
        puts: list[Any] = []

        async def put(self, **kwargs: Any) -> Any:
            self.puts.append(kwargs)
            return {"version": 1, "actor": "someone"}

    port = Port()
    services = replace(
        services_with({"city_edit_layer": port}),
        effects=FixtureJournal(),
        external_effect_operations=frozenset({"fleet.city.edit_layer.put"}),
    )
    projection = _projection(services, "fleet:control")
    preview = asyncio.run(
        dispatch_verb(
            "write",
            projection,
            intent="save my city edits",
            params={"edits": [{"cell": "0:0"}], "base_version": 0},
        )
    )
    assert port.puts == []
    assert preview["ok"] is True
    assert preview["meta"]["resolved_op"] == "fleet.city.edit_layer.put"
    assert preview["meta"]["plan"]["resubmit"]["arguments"]["execute"] is True
