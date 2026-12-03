"""Served city classes: each connector's classes, closure and capabilities (ARBORA-FLEET-R090)."""

from __future__ import annotations

import asyncio
from typing import Any

import pyoxigraph as ox
import pytest

from arbora.api.invoke import OpError, OpResult, invoke
from arbora.api.registry import Effect, Surface
from arbora.fleet import city_ports
from tests.fleet._city_support import caller, services_with

CORE = "https://knuckles-team.github.io/ontology/core#"
INFRA = "https://knuckles-team.github.io/ontology/infrastructure#"
ROWS = {
    "vars": ["server", "class", "ancestor", "capability"],
    "rows": [
        ["beta-mcp", f"{CORE}Document", f"{CORE}Artifact", None],
        ["beta-mcp", f"{CORE}Document", f"{CORE}Thing", None],
        ["alpha-mcp", f"{INFRA}Host", f"{INFRA}Node", f"{CORE}Monitoring"],
        ["alpha-mcp", f"{INFRA}Host", f"{CORE}Thing", f"{CORE}Inventory"],
        ["quiet-mcp", None, None, None],
    ],
}


class FakeGateway:
    async def list(self, caller: Any, **params: Any) -> dict[str, Any]:
        def row(name: str, count: int) -> dict[str, Any]:
            return {"server": name, "surfaces": {"tools": {"count": count}}}

        return {
            "servers": [row("beta-mcp", 7), row("alpha-mcp", 3), row("quiet-mcp", 0)],
            "next_cursor": None,
        }


class Engine:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def __call__(
        self, context: Any, method: str, params: dict[str, Any], **_: Any
    ) -> Any:
        self.sent.append((method, params))
        return ROWS


def _run(bindings: dict[str, Any]) -> Any:
    return asyncio.run(
        invoke(
            "fleet.city.classes",
            {},
            caller(),
            Surface.HTTP,
            services=services_with(bindings),
        )
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    fake = Engine()
    monkeypatch.setattr("arbora.fleet.city_ports.engine_send", fake)
    return fake


@pytest.mark.spec("ARBORA-FLEET-R090")
def test_city_classes_serves_classes_closure_capabilities_and_tool_count(
    engine: Engine,
) -> None:
    result = _run(
        {"city_rules": city_ports.GraphCityPort(), "fleet_gateway": FakeGateway()}
    )
    assert isinstance(result, OpResult) and result.code == "OK", result
    assert result.value == {
        "connectors": [
            {
                "server": "alpha-mcp",
                "classes": [f"{INFRA}Host"],
                "closure": [f"{CORE}Thing", f"{INFRA}Node"],
                "capabilities": [f"{CORE}Inventory", f"{CORE}Monitoring"],
                "tool_count": 3,
            },
            {
                "server": "beta-mcp",
                "classes": [f"{CORE}Document"],
                "closure": [f"{CORE}Artifact", f"{CORE}Thing"],
                "capabilities": [],
                "tool_count": 7,
            },
            {
                "server": "quiet-mcp",
                "classes": [],
                "closure": [],
                "capabilities": [],
                "tool_count": 0,
            },
        ]
    }
    # One fixed engine Sparql request, no connector or class name in it.
    assert engine.sent == [("Sparql", {"query": city_ports.CLASSES_SPARQL})]
    assert "alpha" not in city_ports.CLASSES_SPARQL
    ox.Store().query(city_ports.CLASSES_SPARQL)


@pytest.mark.spec("ARBORA-FLEET-R090")
def test_city_classes_refuses_unbound_ports_and_is_a_scoped_read(
    engine: Engine,
) -> None:
    for bindings in ({}, {"city_rules": city_ports.GraphCityPort()}):
        refused = _run(bindings)
        assert isinstance(refused, OpError) and refused.code == "UNAVAILABLE"
    assert engine.sent == []

    from arbora.api.ops import fleet_city

    spec = next(o for o in fleet_city.operations() if o.id == "fleet.city.classes")
    assert spec.effect is Effect.READ and spec.scopes == frozenset({"fleet:read"})


@pytest.mark.spec("ARBORA-FLEET-R090")
def test_every_pack_term_in_the_query_is_defined_by_the_published_ontology() -> None:
    import re
    from pathlib import Path

    import medulla

    folder = Path(medulla.__file__).parent / "ontology"
    pack = (folder / "connector_pack-v1.ttl").read_text(encoding="utf-8")
    terms = set(re.findall(r"\bcp:(\w+)", city_ports.CLASSES_SPARQL))
    assert terms >= {"Connector", "componentId", "providesCapability", "realizedBy"}
    for term in terms:
        assert re.search(rf"^cp:{term} a ", pack, re.M), term
