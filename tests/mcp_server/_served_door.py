"""The served door for the skill tests: the real registry, the real invoke path.

``projection`` composes the real invocation chokepoint over the fleet city
operations with recorded ports (public sample content), and ``discovery`` serves
``find`` over the whole real registry.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from arbora.api.invoke import invoke
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.mcp.verbs import MCPProjection
from arbora.api.ops.registry_factory import get_registry
from arbora.api.policy.eunomia import PolicyGate
from arbora.observability.state import SubsystemWindows
from tests.api._support import make_verified_caller
from tests.api.test_invoke_contract import FixtureJournal
from tests.fleet._city_support import services_with
from tests.fleet.test_city_edit_layer_served import FakeEditPort

SCOPES = frozenset(
    {
        "fleet:control",
        "fleet:read",
        "mcp:discover",
        "mcp:delegate",
        "kg:read",
        "kg:write",
        "node:read",
        "identity:read",
        "graph:read",
        "profile:write",
        "agent:library-read",
        "agent:library-write",
        "workstream:read",
        "workstream:write",
    }
)


def caller() -> Any:
    return make_verified_caller("fleet:read")(effective_scopes=SCOPES)


class CityPort(FakeEditPort):
    async def layout(self, *, tenant: str, context: Any) -> Any:
        return {"districts": [{"id": "district:one", "name": "Old Town"}]}


def projection(registry: Any = None, who: Any = None) -> MCPProjection:
    """The projection: city ports bound, plan replay on, the registry as given."""
    port = CityPort()
    services = services_with({"city_edit_layer": port, "city_layout": port})
    services = dataclasses.replace(
        services,
        registry=registry or services.registry,
        effects=FixtureJournal(),
        external_effect_operations=frozenset({"fleet.city.edit_layer.put"}),
    )
    return MCPProjection(
        services.registry,
        services,
        IntentResolver(),
        who or caller,
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )


def real_registry() -> Any:
    return get_registry()


async def describe(registry: Any, op: str) -> dict[str, Any]:
    """What ``find(op=...)`` returns for one operation of the real registry."""
    from arbora.api.mcp.discovery import find_visible

    found = await find_visible(
        registry=registry,
        caller=caller(),
        policy_gate=PolicyGate("none"),
        resolver=IntentResolver(),
        fleet_search=None,
        budget_s=5.0,
        fleet_catalog=None,
        intent=None,
        op=op,
        params={},
        scope_ref="scope",
    )
    return dict(found["items"][0])
