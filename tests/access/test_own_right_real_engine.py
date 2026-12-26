"""Arbora asks the engine with its own right for a person whose right it has checked.

The engine gives ``security:check``, ``lease:read`` and ``capacity:read`` to a service
alone. The handlers run here against a real engine: a person's own request is refused by
the engine, and the same question through the operation is answered.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import engine_calls
from arbora.api.ops.access_service import check_access, list_leases
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.fleet.capacity_leases import EngineCapacityLeases
from arbora.security.actor_context import SessionUse
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT, TENANT_GRAPH

OWN_RIGHTS = {"capacity:read", "capacity:admin", "lease:read", "security:check"}


def _context(runtime: Runtime, principal: str = OWNER) -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(
            tenant=TENANT,
            principal=principal,
            engine_claims=runtime.claims(principal, {"graph:read"}),
        ),
        service_identity=False,
        operation_services=SimpleNamespace(runtime=runtime),
    )


async def _allowed(context: Any, graph: str, agent: str) -> bool:
    question = {"graph": graph, "agent_id": agent, "action": "read"}
    runtime = context.operation_services.runtime
    async with runtime.as_principal(context.caller.principal, "graph:read") as own:
        context.client = own
        return (await check_access(context, question, None))["allowed"]


async def _ask_everything(stack: dict[str, Any]) -> None:
    from medulla import EngineResponseError

    from arbora.api.invoke.pipeline import OperationRefused

    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    context = _context(runtime)

    async with runtime.as_principal(OWNER, "kg:read") as person:
        with pytest.raises(EngineResponseError):
            await person.consensus.check_access(AGENT, "read", graph=TENANT_GRAPH)

    assert await _allowed(context, TENANT_GRAPH, AGENT) is True
    assert await _allowed(context, TENANT_GRAPH, "agent:nobody") is False
    assert await _allowed(context, "no-such-graph", AGENT) is False
    # A caller that may not read the graph learns nothing about the others.
    stranger = _context(runtime, "person:stranger")
    assert await _allowed(stranger, TENANT_GRAPH, AGENT) is False

    page = await list_leases(context, {}, None)
    assert page["leases"] == []
    with pytest.raises(OperationRefused) as absent:
        await EngineCapacityLeases().status(context, tenant=TENANT, lease_id="none")
    assert absent.value.code == "NOT_FOUND"


@pytest.mark.real_boot
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
@pytest.mark.spec("ARBORA-IDENTITY-R051")
def test_a_question_that_only_a_service_may_ask_is_answered_for_a_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def graph(_context: Any) -> str:
        return TENANT_GRAPH

    monkeypatch.setattr(engine_calls, "caller_dispatch_graph", graph)
    with _engine_process() as stack:
        asyncio.run(_ask_everything(stack))


@pytest.mark.spec("ARBORA-IDENTITY-R051")
def test_a_deployment_gives_the_process_these_rights() -> None:
    assert OWN_RIGHTS <= set(PROCESS_IDENTITY_ROLES)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-IDENTITY-R051")
@pytest.mark.parametrize("right", sorted(OWN_RIGHTS))
async def test_a_run_started_meanwhile_gets_the_rights_of_the_person_only(
    right: str,
) -> None:
    from arbora.security.actor_context import ActorContext, ActorType, use_actor
    from arbora.security.delegation import (
        DelegationMode,
        enforce_ceiling,
        resolve_principal_identity,
    )

    opened: list[frozenset[str]] = []

    @asynccontextmanager
    async def as_service(_tenant: str, *, required_scopes: frozenset[str]) -> Any:
        opened.append(required_scopes)
        yield object()

    runtime = SimpleNamespace(as_service=as_service, service_scopes=OWN_RIGHTS)
    context = SimpleNamespace(
        caller=SimpleNamespace(tenant=TENANT, principal=OWNER),
        operation_services=SimpleNamespace(runtime=runtime),
    )
    person = ActorContext(
        OWNER,
        ActorType.HUMAN,
        roles=("ops:read", "work:read"),
        tenant_id=TENANT,
        used_by=SessionUse.REQUEST,
    )
    with use_actor(person):
        async with engine_calls.process_client(context, right):
            identity = resolve_principal_identity()
            lent = enforce_ceiling(
                [*OWN_RIGHTS, "work:read"], identity.ceiling, mode=DelegationMode.ON
            )
    assert opened == [frozenset({right})]
    assert (identity.principal, lent.effective) == (OWNER, ("work:read",))


@pytest.mark.spec("ARBORA-IDENTITY-R051")
def test_no_operation_is_offered_to_people_that_no_person_can_call() -> None:
    from arbora.api.ops.registry_factory import get_registry
    from arbora.security.scope_registry import scope_classes

    classes = scope_classes()
    closed = {
        (op.id, scope)
        for op in get_registry()
        if op.principals.value != "service_only"
        for scope in op.scopes
        if classes.get(scope) == "service-only"
    }
    assert closed == set()
