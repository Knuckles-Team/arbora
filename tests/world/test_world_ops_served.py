"""Served world operations: the world-query family through the real chokepoint.

Round-trips the ``world.*`` operations through the real invocation chokepoint
(ARBORA-WORLD-R001): arbora serves each envelope the composed world port
computes from the tenant graph, unchanged — no second registry and no store in
arbora. An uncomposed port fails closed with a typed ``UNAVAILABLE``, and the
port's typed refusals are preserved in the closed error enum.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest

from arbora.api.invoke import OpError, OpResult, invoke
from arbora.api.invoke.executor import BoundOperationRuntime
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.mcp.verbs import dispatch_verb
from arbora.api.ops import world as world_ops
from arbora.api.policy.eunomia import PolicyGate
from arbora.api.registry import Registry, Surface
from arbora.mcp_server.serving import MCPProjection
from arbora.observability.state import SubsystemWindows
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import setup_services

pytestmark = pytest.mark.spec("ARBORA-WORLD-R001")

caller = make_verified_caller("fleet:read")

#: One envelope per operation: the shapes the Phase 5 renderers consume.
BBOX_ENVELOPE = {
    "version": 1,
    "bbox": {"west": 13.0, "south": 52.0, "east": 14.0, "north": 53.0},
    "labels": ["Fix", "Place"],
    "items": [
        {
            "id": "fix:D-ABCD:1733443200",
            "class": "Fix",
            "name": "LH123",
            "geoLatitude": 52.52,
            "geoLongitude": 13.405,
            "observedAt": "2024-12-06T00:00:00+00:00",
            "estimateKind": "observed",
            "source": "opensky",
        }
    ],
    "total": 1,
    "truncated": False,
}
NEARBY_ENVELOPE = {
    "version": 1,
    "center": {"latitude": 52.52, "longitude": 13.405},
    "radius_km": 50.0,
    "items": [],
    "total": 0,
    "truncated": False,
}
TRACK_ENVELOPE = {
    "version": 1,
    "asset": "D-ABCD",
    "fixes": [],
    "count": 0,
    "first_seen": None,
    "last_seen": None,
}
TIMELINE_ENVELOPE = {
    "version": 1,
    "window": {
        "start": "2024-12-06T00:00:00+00:00",
        "end": "2024-12-07T00:00:00+00:00",
    },
    "items": [],
    "total": 0,
    "truncated": False,
}
ROLLUP_ENVELOPE = {
    "version": 1,
    "layers": [],
    "classes_total": 20,
    "generated_at": "2026-12-06T00:00:00+00:00",
}
RESOLVE_ENVELOPE = {
    "version": 1,
    "entity": "fix:D-ABCD:1733443200",
    "found": True,
    "node": {
        "id": "fix:D-ABCD:1733443200",
        "class": "Fix",
        "properties": {},
        "provenance": {
            "tenant": "tenant:one",
            "node": "fix:D-ABCD:1733443200",
            "source": "graph",
        },
    },
}

ENVELOPES = {
    "world.bbox": BBOX_ENVELOPE,
    "world.nearby": NEARBY_ENVELOPE,
    "world.track": TRACK_ENVELOPE,
    "world.timeline": TIMELINE_ENVELOPE,
    "world.layers.rollup": ROLLUP_ENVELOPE,
    "world.entity.resolve": RESOLVE_ENVELOPE,
}

PARAMS: dict[str, dict[str, Any]] = {
    "world.bbox": {"west": 13.0, "south": 52.0, "east": 14.0, "north": 53.0},
    "world.nearby": {"latitude": 52.52, "longitude": 13.405, "radius_km": 50.0},
    "world.track": {"asset": "D-ABCD"},
    "world.timeline": {
        "start": "2024-12-06T00:00:00Z",
        "end": "2024-12-07T00:00:00Z",
    },
    "world.layers.rollup": {},
    "world.entity.resolve": {"entity": "fix:D-ABCD:1733443200"},
}

_OP_BY_METHOD = {
    "bbox": "world.bbox",
    "nearby": "world.nearby",
    "track": "world.track",
    "timeline": "world.timeline",
    "layers": "world.layers.rollup",
    "resolve": "world.entity.resolve",
}


class _ClaimsClient:
    """One shared fake client that records the bound per-request claims."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] | None = None

    @contextlib.contextmanager
    def use_verified_context(self, claims: dict[str, Any]):
        self.claims = claims
        try:
            yield self
        finally:
            self.claims = None


class FakeWorldPort:
    """A recorded ``WorldQueryPort`` double: the envelopes, no logic."""

    def __init__(
        self, *, refusals: dict[str, tuple[str, dict[str, Any]]] | None = None
    ) -> None:
        self.refusals = refusals or {}
        self.calls: list[str] = []

    def _answer(self, method: str, **kwargs: Any) -> Any:
        self.calls.append(method)
        refusal = self.refusals.get(method)
        if refusal is not None:
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused(*refusal)
        return ENVELOPES[_OP_BY_METHOD[method]]

    async def bbox(self, **kwargs: Any) -> Any:
        return self._answer("bbox", **kwargs)

    async def nearby(self, **kwargs: Any) -> Any:
        return self._answer("nearby", **kwargs)

    async def track(self, **kwargs: Any) -> Any:
        return self._answer("track", **kwargs)

    async def timeline(self, **kwargs: Any) -> Any:
        return self._answer("timeline", **kwargs)

    async def layers(self, **kwargs: Any) -> Any:
        return self._answer("layers", **kwargs)

    async def resolve(self, **kwargs: Any) -> Any:
        return self._answer("resolve", **kwargs)


def _services(port: Any | None) -> Any:
    """One invoke composition whose composite dispatch reaches the real handler."""
    client = _ClaimsClient()

    async def caller_client(_tenant: str) -> Any:
        return client

    async def verify_current(current: Any) -> Any:
        return current

    async def service_client(_tenant: str) -> Any:
        return client

    async def service_claims(_tenant: str, required_scopes: frozenset[str]) -> dict:
        return {
            "principal": "service:arbora",
            "tenant": _tenant,
            "scopes": sorted(required_scopes),
            "policy_version": "v1",
            "delegation": False,
        }

    async def check_access(_client: Any, _current: Any, _subject: str) -> bool:
        return False

    async def eg_dispatch(_binding: Any, _params: Any, _context: Any) -> Any:
        raise AssertionError("world queries never dispatch the engine port")

    runtime = BoundOperationRuntime(
        caller_client=caller_client,
        verify_current=verify_current,
        service_client=service_client,
        service_claims=service_claims,
        check_access=check_access,
        eg_dispatch=eg_dispatch,
        service_scopes=frozenset({"example:execute"}),
        service_principal="service:arbora",
        bindings={} if port is None else {"world_queries": port},
    )
    services, *_rest = setup_services(
        effects=None,
        registry=Registry(world_ops.operations()),
        runtime=runtime,
    )
    return services


def _projection(services: Any) -> MCPProjection:
    return MCPProjection(
        services.registry,
        services,
        IntentResolver(),
        lambda: caller(),
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )


def test_world_ops_serve_the_envelopes_and_refuse_unbound() -> None:
    """HTTP serves every envelope unchanged; uncomposed is typed UNAVAILABLE."""
    port = FakeWorldPort()
    services = _services(port)

    for op_id, envelope in ENVELOPES.items():
        result = asyncio.run(
            invoke(op_id, PARAMS[op_id], caller(), Surface.HTTP, services=services)
        )
        assert isinstance(result, OpResult) and result.code == "OK", result
        # The port's envelope is served unchanged: no logic in arbora.
        assert result.value["value"] == envelope

    assert port.calls == ["bbox", "nearby", "track", "timeline", "layers", "resolve"]

    # The MCP ask verb reaches the same handler through the real pipeline.
    mcp = asyncio.run(
        dispatch_verb(
            "ask", _projection(services), op="world.bbox", params=PARAMS["world.bbox"]
        )
    )
    assert mcp["ok"] is True, mcp
    assert mcp["result"]["value"] == BBOX_ENVELOPE

    # An uncomposed world query fails closed with no envelope.
    unbound = asyncio.run(
        invoke(
            "world.bbox",
            PARAMS["world.bbox"],
            caller(),
            Surface.HTTP,
            services=_services(None),
        )
    )
    assert isinstance(unbound, OpError) and unbound.code == "UNAVAILABLE"
    assert unbound.details == {"reason": "world query engine unbound"}


def test_bbox_refuses_an_inverted_box() -> None:
    """The port's typed INVALID_ARGUMENT is preserved in the closed enum."""
    services = _services(
        FakeWorldPort(
            refusals={
                "bbox": (
                    "INVALID_ARGUMENT",
                    {
                        "reason": "west exceeds east (antimeridian-crossing boxes are not served)"
                    },
                )
            }
        )
    )
    refused = asyncio.run(
        invoke(
            "world.bbox",
            {"west": 14.0, "south": 52.0, "east": 13.0, "north": 53.0},
            caller(),
            Surface.HTTP,
            services=services,
        )
    )
    assert isinstance(refused, OpError) and refused.code == "INVALID_ARGUMENT"


def test_entity_resolve_refuses_an_unknown_entity() -> None:
    """An entity neither identity path answers refuses NOT_FOUND."""
    services = _services(
        FakeWorldPort(refusals={"resolve": ("NOT_FOUND", {"reason": "unknown entity"})})
    )
    refused = asyncio.run(
        invoke(
            "world.entity.resolve",
            {"entity": "fix:nowhere:0"},
            caller(),
            Surface.HTTP,
            services=services,
        )
    )
    assert isinstance(refused, OpError) and refused.code == "NOT_FOUND"


@pytest.mark.spec("ARBORA-WORLD-R008")
def test_every_envelope_echoes_its_query_and_version() -> None:
    """Every served envelope carries version 1 and echoes the query it answers."""
    echoes = {
        "world.bbox": "bbox",
        "world.nearby": "center",
        "world.track": "asset",
        "world.timeline": "window",
        "world.layers.rollup": "layers",
        "world.entity.resolve": "entity",
    }
    services = _services(FakeWorldPort())
    for op_id, echo_key in echoes.items():
        result = asyncio.run(
            invoke(op_id, PARAMS[op_id], caller(), Surface.HTTP, services=services)
        )
        assert isinstance(result, OpResult) and result.code == "OK", result
        served = result.value["value"]
        assert served["version"] == 1, op_id
        assert echo_key in served, op_id
