"""Test-only fleet declarations for transport and lifecycle unit tests.

Production Arbora has no JSON catalog path.  These helpers keep child-runtime
tests small by installing explicit in-memory declarations after constructing a
multiplexer with a reader that must never be called.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

from arbora.api.invoke.audit import ReservationState
from arbora.core.settings import RuntimeConfig
from arbora.fleet.fleet_loader import attach_fleet_loader
from arbora.fleet.gateway_ops import ConfirmingTools
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.state import FleetState
from arbora.observability.state import SubsystemWindows


class _NeverRead:
    async def read(self, *, fresh: bool = False) -> Any:
        raise AssertionError("this unit test did not compose an EG catalog")


def _install(mux: MCPMultiplexer, path: Path) -> MCPMultiplexer:
    if path.is_symlink():
        mux._catalog = {}
        return mux
    document = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    servers = document.get("mcpServers", {})
    if not isinstance(servers, dict):
        mux._catalog = {}
        return mux
    mux._catalog = {}
    for name, config in servers.items():
        if not mux._catalog_entry_admissible(
            name, config, {"mcp-multiplexer", "arbora"}
        ):
            continue
        admitted = mux._admit_catalog_entry(name, config, False)
        if admitted is not None:
            mux._catalog[name] = admitted
    return mux


def fleet_config(**overrides: Any) -> RuntimeConfig:
    """A host config view whose named settings are overridden, never the environment."""
    config = RuntimeConfig()
    for name, value in overrides.items():
        setattr(config, name, value)
    return config


def multiplexer_from_fixture(path: Path, **overrides: Any) -> MCPMultiplexer:
    fleet = FleetState(config=fleet_config(**overrides))
    return _install(MCPMultiplexer(_NeverRead(), fleet=fleet), path)


def attach_multiplexer_from_fixture(host: Any, path: Path) -> MCPMultiplexer:
    return _install(
        attach_fleet_loader(host, catalog_reader=_NeverRead(), fleet=FleetState()),
        path,
    )


def _items(servers: tuple[str, ...]) -> tuple[Any, ...]:
    """One read-only synthetic tool per fixture server."""
    from arbora.fleet.catalog_items import CatalogItem

    return tuple(
        CatalogItem(
            f"fleet:tool:{name}/tool",
            "tool",
            "tool",
            server=name,
            schema={"type": "object"},
            annotations={"readOnlyHint": True},
        )
        for name in servers
    )


def _delegation(child_calls: bool, mux: MCPMultiplexer, stub: Any) -> Any:
    """The real multiplexer delegation when children are called, else ``stub``."""
    from arbora.fleet.gateway_ops import oauth_delegated_call_for_mux

    return {True: oauth_delegated_call_for_mux(mux), False: stub}[child_calls]


async def bind_governed_forwarder_fixture(
    mux: MCPMultiplexer,
    result: Any,
    *,
    servers: tuple[str, ...] = ("synthetic",),
    child_calls: bool = False,
    session: Any = "fixture:session",
) -> Any:
    """Bind real invoke/gateway code to explicit synthetic read authorities.

    Only child transport, audit, identity refresh and durable-owner ports are
    fixture doubles. No production authority is supplied by this helper.
    ``child_calls`` routes the gateway's delegated call through the real
    multiplexer child transport (one tool per ``servers`` entry) instead of
    answering from ``result``; ``session`` is the caller's verified session.
    """
    from contextlib import asynccontextmanager
    from operator import attrgetter
    from types import SimpleNamespace

    from fastmcp import FastMCP

    from arbora.api.errors import FleetRefusal
    from arbora.api.invoke import InvokeServices, VerifiedCaller, invoke
    from arbora.api.invoke.audit import EffectReservation
    from arbora.api.mcp.verbs import MCPProjection
    from arbora.api.ops.fleet import handle_fleet_call, operations
    from arbora.api.policy import PolicyGate
    from arbora.api.registry import Registry, Surface
    from arbora.fleet.catalog_items import FleetCatalog
    from arbora.fleet.fleet_loader import make_governed_tool_mount
    from arbora.fleet.gateway_ops import (
        FleetGateway,
        tool_for_multiplexer_ops,
    )
    from arbora.fleet.multiplexer_ops import MultiplexerOps
    from arbora.fleet.session_loads import SessionLoads
    from arbora.mcp_server.registration import (
        RESIDENT_NAMES,
        FleetMCPBinding,
        register_mcp_tools,
    )

    scopes = frozenset({"mcp:discover", "mcp:delegate"})
    caller = VerifiedCaller(
        principal="fixture:person",
        tenant="fixture:tenant",
        effective_scopes=scopes,
        engine_claims={
            "principal": "fixture:person",
            "tenant": "fixture:tenant",
            "scopes": list(scopes),
            "policy_version": "fixture:v1",
            "delegation": False,
        },
        principal_kind="human",
        authenticated=True,
        delegated=False,
        credential_kind="session",
        policy_revision="fixture:v1",
        request_id="fixture:request",
        session=session,
    )
    state = SimpleNamespace(caller=caller, result=result, dispatches=[], child_calls=[])
    items = _items(servers)
    mcp = FastMCP("governed-fixture")
    registry = Registry(operations())
    policy = PolicyGate(mode="none")

    async def allowed(*_args):
        return True

    async def source():
        return items

    async def bound_invoke(op, params, current, surface):
        return await invoke(
            op, params, current, Surface(surface), services=state.services
        )

    def native_name(item):
        return f"{item.server}__tool"

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], allowed),
        sessions=SessionLoads(),
        loadable=allowed,
        callable_item=allowed,
        mount=make_governed_tool_mount(mcp, mux, native_name, RESIDENT_NAMES),
        notify=allowed,
        invoke=bound_invoke,
        health=lambda: {},
        native_name=native_name,
        session_key_for=lambda _current: "fixture:session",
    )

    async def stub_delegated(server, tool, arguments, current):
        assert current.principal == caller.principal
        state.child_calls.append((server, tool, arguments))
        if state.result.is_error:
            raise FleetRefusal("CHILD_REFUSED", server, tool)
        return state.result.model_dump(mode="json", by_alias=True)

    gateway = FleetGateway(
        tool_for=tool_for_multiplexer_ops(ops),
        policy_check=allowed,
        delegated_call=_delegation(child_calls, mux, stub_delegated),
        catalog_ops=ops,
        confirming_tools=ConfirmingTools(),
    )

    state.gateway = gateway

    async def current(supplied):
        assert supplied.principal == state.caller.principal
        assert supplied.tenant == state.caller.tenant
        return supplied

    @asynccontextmanager
    async def as_caller(supplied):
        assert supplied.principal == caller.principal
        yield object()

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("read fixture reached an unexpected service/plan port")

    async def dispatch(op, params, context):
        state.dispatches.append(op.id)
        return await handle_fleet_call(context, params, op)

    runtime = SimpleNamespace(
        service_scopes=frozenset(),
        bindings={"fleet_gateway": gateway},
        verify_current=current,
        as_caller=as_caller,
        as_service=forbidden,
        check_subject_access=forbidden,
        dispatch=dispatch,
    )
    state.services = InvokeServices(
        config=RuntimeConfig(),
        registry=registry,
        runtime=runtime,
        plans=SimpleNamespace(issue=forbidden, validate=forbidden, consume=forbidden),
        policy_gate=policy,
        audit_preflight=AsyncMock(return_value="fixture:audit"),
        audit_write=AsyncMock(),
        # Only this fixture's synthetic fleet coordinator owns replay coverage.
        external_effect_operations=frozenset({"fleet.call"}),
        effects=SimpleNamespace(
            reserve=AsyncMock(
                return_value=EffectReservation(
                    "fixture:reservation", ReservationState("acquired")
                )
            ),
            complete=AsyncMock(),
        ),
        fleet_effect=gateway.effect,
    )
    projection = MCPProjection(
        registry=registry,
        services=state.services,
        resolver=None,
        caller_for_request=lambda: state.caller,
        policy_gate=policy,
        invoke=invoke,
        windows=SubsystemWindows(),
    )
    state.binding = FleetMCPBinding(projection, ops, lambda _current: "fixture:session")
    await register_mcp_tools(mcp, mux, state.binding)
    await ops.load(caller, items=list(map(attrgetter("id"), items)))
    return state
