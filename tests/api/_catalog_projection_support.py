"""Shared harness for the catalog-projection served tests.

The projection rows (ARBORA-CATALOG-PROJECTION) drive the served listing, the
engine-ranked search and the single-tool invocation seam through the real invoke
pipeline over a synthetic, mutable fleet catalog. This module composes that
stack: a ``MultiplexerOps`` over a ``FleetCatalog`` fed by an in-memory source,
a ``FleetGateway`` bound to it, and an ``InvokeServices`` over the production
registry. The runtime dispatch routes the fleet operations to the real fleet
handlers, and :func:`console_list` drives the real ``arbora tools list`` over
the served app, so a projection listing enters the same pipeline a served
request would. There is no projection operation: the console projects the
served ``fleet.catalog.list`` page.

The catalog universe is part of every test's declared scope: ``state.items`` is
the mutable universe a test drives, and a test that asserts a listing fails when
that universe is empty (the gate doctrine's empty-universe rule).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from arbora.api.invoke import InvokeServices, VerifiedCaller, invoke
from arbora.api.invoke.audit import EffectReservation, ReservationState
from arbora.api.ops.fleet import (
    handle_fleet_call,
    handle_fleet_operation,
)
from arbora.api.policy import PolicyGate
from arbora.api.registry import Surface
from arbora.core.settings import RuntimeConfig
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.catalog_items import CatalogItem, FleetCatalog
from arbora.fleet.gateway_ops import (
    ConfirmingTools,
    FleetGateway,
    tool_for_multiplexer_ops,
)
from arbora.fleet.multiplexer_ops import MultiplexerOps
from arbora.fleet.session_loads import SessionLoads
from arbora.security.actor_context import SessionUse
from tests._stated_calls import stated_calls

#: The scopes a projection caller holds: discovery for the listing and search,
#: delegation for the single-tool invocation seam.
PROJECTION_SCOPES = ("mcp:discover", "mcp:delegate")

#: The served registry, cached: the console client's registry-digest check
#: (ARBORA-OPS-R025.1) compares the served envelope's digest with the client's
#: ``registry_digest()``, which is the production registry's. The served app
#: must stamp the same digest, so it serves the same registry.
_SERVED_REGISTRY: Any = None


def served_registry() -> Any:
    """The production registry the console client checks digests against."""
    global _SERVED_REGISTRY
    if _SERVED_REGISTRY is None:
        from arbora.api.ops.registry_factory import get_registry

        _SERVED_REGISTRY = get_registry()
    return _SERVED_REGISTRY


def caller_for(
    scopes: tuple[str, ...] = PROJECTION_SCOPES,
    principal: str = "alice",
    tenant: str = "tenant",
    session: Any = "session-a",
) -> VerifiedCaller:
    """A minted verified caller; the default scopes discover and delegate."""
    return VerifiedCaller(
        principal=principal,
        tenant=tenant,
        effective_scopes=frozenset(scopes),
        engine_claims={
            "principal": principal,
            "tenant": tenant,
            "scopes": list(scopes),
            "policy_version": "p1",
            "delegation": False,
        },
        principal_kind="human",
        authenticated=True,
        delegated=False,
        credential_kind="session",
        policy_revision="p1",
        request_id=f"request:{tenant}:{principal}",
        session=session,
    )


def session_caller_for(
    scopes: tuple[str, ...] = PROJECTION_SCOPES,
    principal: str = "alice",
    tenant: str = "tenant",
) -> VerifiedCaller:
    """A verified caller carrying a minted ``GraphSession``.

    The single-tool invocation seam (``fleet.call``) requires a verified fleet
    session on the caller (``arbora/fleet/gateway_ops.py`` admits the call only
    with a session). This mints a real :class:`GraphSession` from an
    authenticated :class:`ActorContext` so the served run path admits and the
    endpoint's session scope binds. The caller's credential (principal, tenant,
    scopes) is what the run carries to the child.
    """
    import time

    from arbora.security.actor_context import ActorContext, ActorType
    from arbora.security.session import GraphSession

    actor = ActorContext(
        actor_id=f"person:{principal}",
        actor_type=ActorType.HUMAN,
        roles=scopes,
        tenant_id=tenant,
        authenticated=True,
        credential_expires_at=int(time.time()) + 3600,
        session_ref=f"session-{principal}",
        used_by=SessionUse.REQUEST,
    )
    session = GraphSession(actor=actor, tenant=tenant, scopes=frozenset(scopes))
    return caller_for(
        scopes=scopes, principal=principal, tenant=tenant, session=session
    )


def tool_item(server: str, name: str, **kwargs: Any) -> CatalogItem:
    """One synthetic tool catalog item of the projection universe: a declared write."""
    kwargs.setdefault("annotations", {"destructiveHint": False})
    return CatalogItem(
        f"fleet:tool:{server}/{name}",
        "tool",
        name,
        server=server,
        **kwargs,
    )


def resource_item(server: str, name: str, **kwargs: Any) -> CatalogItem:
    """One synthetic resource catalog item of the projection universe."""
    return CatalogItem(
        f"fleet:resource:{server}/{name}",
        "resource",
        name,
        server=server,
        **kwargs,
    )


def prompt_item(server: str, name: str, **kwargs: Any) -> CatalogItem:
    """One synthetic prompt catalog item of the projection universe."""
    return CatalogItem(
        f"fleet:prompt:{server}/{name}",
        "prompt",
        name,
        server=server,
        **kwargs,
    )


def _stated(items: list[CatalogItem]) -> AskedCalls:
    return stated_calls(*((str(item.server), item.name) for item in items))


async def projection_harness(
    items: list[CatalogItem],
    *,
    ranker: Any = None,
    reachable: bool = True,
    scopes: tuple[str, ...] = PROJECTION_SCOPES,
) -> SimpleNamespace:
    """The served projection stack bound to a synthetic, mutable catalog.

    ``state.items`` is the universe the listing reads; mutate it between two
    reads to prove the listing is live. ``state.reachable`` False makes the
    catalog source raise, so the listing refuses ``UNAVAILABLE`` instead of
    answering empty. ``ranker`` is the engine ranking port of the multiplexer
    (``None`` leaves the catalog order standing and no ranking marker).
    """
    state = SimpleNamespace(
        items=items,
        reachable=reachable,
        dispatches=[],
        dispatch_callers=[],
        child_calls=[],
        last_caller=None,
        ranker=ranker,
        ranker_raises=False,
    )

    async def source() -> list[CatalogItem]:
        return list(state.items)

    async def visible(_item: CatalogItem, _caller: Any) -> bool:
        return True

    async def loadable(_item: Any, _caller: Any) -> bool:
        return True

    async def policy(_server: str, _tool: str, _caller: Any) -> bool:
        # The gateway's call policy is keyed by server and tool, not by item.
        return True

    async def mount(_item: Any, _call: Any) -> None:
        return None

    async def notify(_key: str) -> bool:
        return True

    async def invoke_op(op: Any, params: Any, current: Any, surface: str) -> Any:
        return await invoke(
            op, params, current, Surface(surface), services=state.services
        )

    async def delegated(server: str, tool: str, arguments: dict, caller: Any) -> Any:
        state.child_calls.append((server, tool, dict(arguments)))
        state.last_caller = caller
        return {"content": [{"type": "text", "text": "ok"}]}

    async def rank(
        _caller: Any,
        *,
        query: str,
        tools: list[str],
        role: str | None = None,
        context_budget_tokens: int | None = None,
    ) -> list[str]:
        if state.ranker_raises:
            raise RuntimeError("engine ranking unavailable")
        order = state.ranker
        if order is None:
            raise RuntimeError("no engine ranking bound")
        return list(order)

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], visible),
        sessions=SessionLoads(),
        loadable=loadable,
        callable_item=loadable,
        mount=mount,
        notify=notify,
        invoke=invoke_op,
        health=lambda: {},
        session_key_for=lambda caller: f"{caller.tenant}:{caller.principal}",
        tool_ranker=rank,
    )
    gateway = FleetGateway(
        tool_for=tool_for_multiplexer_ops(ops),
        policy_check=policy,
        delegated_call=delegated,
        catalog_ops=ops,
        confirming_tools=ConfirmingTools(),
        asked_calls=_stated(items),
    )

    async def verify_current(supplied: Any) -> Any:
        return supplied

    @asynccontextmanager
    async def as_caller(_supplied: Any):
        yield object()

    @asynccontextmanager
    async def as_service(_tenant: str, *, required_scopes: frozenset[str]):
        yield object()

    async def check_subject_access(_supplied: Any, _subject: Any) -> bool:
        return True

    async def dispatch(op: Any, params: Any, context: Any) -> Any:
        state.dispatches.append(op.id)
        # Every interaction enters through the one invoke pipeline under the
        # caller's request identity (R007.3): record it so the attribution test
        # can assert each dispatched read/run carried the caller's identity.
        state.dispatch_callers.append(
            getattr(getattr(context, "caller", None), "request_id", "")
        )
        if not state.reachable and op.id.startswith("fleet.catalog"):
            # The served catalog read itself reports the catalog unreachable,
            # the same typed refusal an unbound fleet catalog answers
            # (arbora/fleet/city_ports.py). The projection propagates it and
            # never answers empty.
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused("UNAVAILABLE", {"reason": "catalog unreachable"})
        if op.id == "fleet.call":
            return await handle_fleet_call(context, params, op)
        return await handle_fleet_operation(context, params, op)

    runtime = SimpleNamespace(
        service_scopes=frozenset(),
        bindings={"fleet_gateway": gateway},
        verify_current=verify_current,
        as_caller=as_caller,
        as_service=as_service,
        check_subject_access=check_subject_access,
        dispatch=dispatch,
    )

    state.ops = ops
    state.gateway = gateway
    state.services = InvokeServices(
        config=RuntimeConfig(),
        registry=served_registry(),
        runtime=runtime,
        plans=SimpleNamespace(
            issue=AsyncMock(), validate=AsyncMock(), consume=AsyncMock()
        ),
        policy_gate=PolicyGate(mode="none"),
        # The production registry carries engine-generated operations whose
        # params are schema refs; the authority check requires a validator when
        # any are present. The projection surface invokes only Pydantic-param
        # operations, so the validator is never reached for them.
        schema_validate=lambda _ref, params: params,
        audit_preflight=AsyncMock(return_value="audit:one"),
        audit_write=AsyncMock(),
        effects=SimpleNamespace(
            reserve=AsyncMock(
                return_value=EffectReservation(
                    "reservation:one", ReservationState("acquired")
                )
            ),
            complete=AsyncMock(),
        ),
        external_effect_operations=frozenset({"fleet.call"}),
        fleet_effect=gateway.effect,
    )
    state.caller = caller_for(scopes)
    return state


async def search(state: SimpleNamespace, caller: Any, **params: Any) -> Any:
    """Drive one ``fleet.catalog.search`` through the real pipeline."""
    return await invoke(
        "fleet.catalog.search", params, caller, Surface.HTTP, services=state.services
    )


async def run_tool(state: SimpleNamespace, caller: Any, **params: Any) -> Any:
    """Drive one ``fleet.call`` through the real pipeline."""
    return await invoke(
        "fleet.call", params, caller, Surface.HTTP, services=state.services
    )


class _FakeAuthenticator:
    """The served HTTP authenticator: every request is the harness caller."""

    def __init__(self, caller: Any) -> None:
        self._caller = caller

    async def authenticate(self, _request: Any) -> Any:
        return self._caller

    def is_console_request(self, _request: Any, _caller: Any) -> bool:
        return False


async def _allow_every(_op: Any, _caller: Any) -> bool:
    return True


def served_app(state: SimpleNamespace, caller: Any | None = None):
    """The real ``/api/v1`` application bound to the harness services.

    The HTTP routes register from the registry's OpSpecs, so ``fleet.catalog.list``
    is served at ``POST /api/v1/ops/fleet.catalog.list`` through the same invoke
    pipeline a served request would. The caller is the verified person the endpoint authenticates as;
    it carries no bound session so the endpoint's session scope is a no-op and the
    caller authority flows through the invoke pipeline unchanged.
    """
    from fastapi import FastAPI

    from arbora.api.http.app import create_api_application
    from arbora.core.settings import RuntimeConfig

    # The served caller carries no bound session: the endpoint's session scope
    # is then a no-op and the caller's authority flows through the invoke
    # pipeline unchanged (the pipeline never needs the session for these reads).
    caller = caller or caller_for(session=None)
    app = create_api_application(
        services=state.services,
        visibility=_allow_every,
        authenticator=_FakeAuthenticator(caller),
        invoke=invoke,
        config=RuntimeConfig(),
    )
    root = FastAPI()
    root.mount("/api/v1", app)
    return root


#: The served base URL and the synthetic bearer the console tests use.
BASE_URL = "http://served"
TOKEN = "fixture-token"  # sanitizer:ignore - synthetic fixture bearer for the served-app test, never authenticates


def console_list(app: Any, *argv: str) -> tuple[int, str, str]:
    """Run the real ``arbora tools list`` against the served app.

    The console builds no transport of its own here: it is handed the real
    :class:`~arbora.client.http.HttpTransport` over the app, and the identity
    path answers through an injected reader, so no process environment is
    touched. Returns ``(exit code, stdout, stderr)``.
    """
    import contextlib
    import io

    import httpx

    from arbora.client import tools_cli
    from arbora.client.http import HttpTransport
    from tests.client._stub_transport import identity_reader

    transport = HttpTransport(BASE_URL, TOKEN, transport=httpx.ASGITransport(app=app))
    identity = identity_reader({"ARBORA_URL": BASE_URL, "ARBORA_TOKEN": TOKEN})
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = tools_cli.main(["list", *argv], transport=transport, read=identity)
    return code, out.getvalue(), err.getvalue()
