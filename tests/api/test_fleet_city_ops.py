"""The fleet serves each connector's classes and capabilities (ARBORA-FLEET-R090)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.invoke import OpError, OpResult, invoke
from arbora.api.registry import Effect, Surface
from tests.engine_wire import iri, literal, sparql_table
from tests.fleet._city_support import caller, services_with

CORE = "https://knuckles-team.github.io/ontology/core#"
INFRA = "https://knuckles-team.github.io/ontology/infrastructure#"

ROWS = [
    {"server": "beta", "kind": "class", "iri": f"{INFRA}Proxy"},
    {"server": "beta", "kind": "closure", "iri": f"{CORE}Service"},
    {"server": "beta", "kind": "closure", "iri": f"{INFRA}Network"},
    {"server": "beta", "kind": "capability", "iri": f"{CORE}ReverseProxyCapability"},
    {"server": "alpha", "kind": "class", "iri": f"{CORE}Agent"},
]


class FakeGateway:
    def __init__(self) -> None:
        self.reads = 0

    async def servers(self, caller: Any, **params: Any) -> dict[str, Any]:
        self.reads += 1
        if params.get("cursor") is None:
            return {
                "servers": [{"name": "alpha", "tool_count": 3}],
                "next_cursor": "alpha",
            }
        return {"servers": [{"name": "beta", "tool_count": 7}], "next_cursor": None}


def _run(monkeypatch: pytest.MonkeyPatch, bindings: dict[str, Any]) -> Any:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def fake_send(context: Any, method: str, params: dict[str, Any], **_k: Any):
        sent.append((method, params))
        return sparql_table(
            ["server", "kind", "iri"],
            [[literal(r["server"]), literal(r["kind"]), iri(r["iri"])] for r in ROWS],
        )

    monkeypatch.setattr("arbora.api.ops.fleet_city.engine_send", fake_send)
    result = asyncio.run(
        invoke(
            "fleet.city.classes",
            {},
            caller(),
            Surface.HTTP,
            services=services_with(bindings),
        )
    )
    return result, sent


@pytest.mark.spec("ARBORA-FLEET-R090")
def test_city_classes_serves_classes_closure_capabilities_and_tool_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = FakeGateway()
    result, sent = _run(monkeypatch, {"fleet_gateway": gateway})
    assert isinstance(result, OpResult) and result.code == "OK", result
    assert [m for m, _ in sent] == ["Sparql"]
    assert result.value["connectors"] == [
        {
            "server": "alpha",
            "classes": [f"{CORE}Agent"],
            "closure": [],
            "capabilities": [],
            "tool_count": 3,
        },
        {
            "server": "beta",
            "classes": [f"{INFRA}Proxy"],
            "closure": [f"{CORE}Service", f"{INFRA}Network"],
            "capabilities": [f"{CORE}ReverseProxyCapability"],
            "tool_count": 7,
        },
    ]
    assert gateway.reads == 2


@pytest.mark.spec("ARBORA-FLEET-R090")
def test_city_classes_refuses_unbound_fleet_and_is_a_scoped_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, sent = _run(monkeypatch, {})
    assert isinstance(result, OpError) and result.code == "UNAVAILABLE"
    assert sent == []
    from arbora.api.ops import fleet_city

    spec = next(o for o in fleet_city.operations() if o.id == "fleet.city.classes")
    assert spec.effect is Effect.READ and spec.scopes == frozenset({"fleet:read"})
