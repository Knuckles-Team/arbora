"""Shared stand-ins for the composed-execution tests (ARBORA-PTE family).

One fake fleet gateway with admitted items, one request context the handler
accepts, fake audit services and fake capacity ports. The context's operation
services are the real invoke pipeline over the production registry: every
in-program call enters ``fleet.call`` through that pipeline exactly as a direct
call does, so its confirmation, principal rule, capacity partition and audit
event are the pipeline's own, not a stand-in's.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from arbora.api.domain.fleet.throttle_service import CapacityThrottled
from arbora.api.invoke import InvokeServices, VerifiedCaller
from arbora.api.invoke.audit import EffectReservation, ReservationState
from arbora.api.invoke.pipeline_services import FleetCallDecision
from arbora.api.ops.composed_execution import ApprovedWrite
from arbora.api.ops.fleet import handle_fleet_call, handle_fleet_operation
from arbora.api.ops.operator_surface import handle_commands_execute
from arbora.api.policy import PolicyGate
from arbora.api.registry import Confirm, Effect, Executor, PrincipalRule
from arbora.core.settings import RuntimeConfig


@dataclass
class FakeTool:
    """One admitted fleet item: its effect, its result, or its refusals."""

    effect: Effect = Effect.READ
    result: Any = field(default_factory=lambda: {"value": 1})
    #: ``None`` takes the rule a real gateway resolves for the effect: a
    #: destructive item needs a plan, an admin item an undelegated human at
    #: the console.
    confirm: Confirm | None = None
    principals: PrincipalRule | None = None

    def resolved_confirm(self) -> Confirm:
        if self.confirm is not None:
            return self.confirm
        return {Effect.DESTRUCTIVE: Confirm.PLAN, Effect.ADMIN: Confirm.CONSOLE}.get(
            self.effect, Confirm.NONE
        )

    def resolved_principals(self) -> PrincipalRule:
        if self.principals is not None:
            return self.principals
        if self.effect is Effect.ADMIN:
            return PrincipalRule.HUMAN_UNDELEGATED
        return PrincipalRule.ANY

    decision_error: Exception | None = None
    call_error: Exception | None = None
    #: A call that never answers; it settles only when its run is disposed.
    hang: bool = False


class FakeGateway:
    """A fleet gateway stand-in: admission at ``effect()``, calls at ``call()``."""

    def __init__(self, tools: dict[tuple[str, str], FakeTool]) -> None:
        self.tools = tools
        self.calls: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
        self.effect_calls: list[tuple[str, str]] = []
        self.on_call_done: Any = None
        self.settled: list[tuple[str, str]] = []
        #: Set when a call that never answers has arrived.
        self.hanging = asyncio.Event()
        self.searches: list[dict[str, Any]] = []

    async def search(self, caller: Any, **params: Any) -> dict[str, Any]:
        """The caller's catalog: every admitted tool whose name holds the query."""
        self.searches.append(params)
        query = str(params.get("query", ""))
        items = [
            {"kind": "tool", "server": server, "name": tool, "description": tool}
            for server, tool in sorted(self.tools)
            if query in tool
        ]
        return {"items": items[: int(params.get("limit", 50))]}

    async def effect(
        self, op: Any, params: dict[str, Any], caller: Any
    ) -> FleetCallDecision:
        key = (params["server"], params["tool"])
        self.effect_calls.append(key)
        tool = self.tools.get(key)
        if tool is None:
            raise PermissionError("fleet tool is not admitted")
        if tool.decision_error is not None:
            raise tool.decision_error
        return FleetCallDecision(
            effect=tool.effect,
            confirm=tool.resolved_confirm(),
            principals=tool.resolved_principals(),
            executor=Executor.CALLER,
            required_scopes=frozenset(),
            executor_scopes=frozenset(),
            subject_id=None,
            credential_mode="delegated",
        )

    async def call(
        self,
        caller: Any,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        **kwargs: Any,
    ) -> Any:
        self.calls.append((server, tool, arguments, kwargs))
        item = self.tools.get((server, tool))
        if item is None:
            raise PermissionError("fleet tool is not admitted")
        if item.call_error is not None:
            raise item.call_error
        await self._hang_if_asked(item, server, tool)
        if self.on_call_done is not None:
            self.on_call_done(server, tool)
        return item.result

    async def _hang_if_asked(self, item: FakeTool, server: str, tool: str) -> None:
        if not item.hang:
            return
        self.hanging.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.settled.append((server, tool))


class FakeAuditServices:
    """The hosted audit services: preflight reserves, write records the event."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def audit_preflight(self, event: Any, audit_class: Any, caller: Any) -> str:
        return "audit-ref-1"

    async def audit_write(
        self, event: Mapping[str, str], audit_class: Any, caller: Any
    ) -> None:
        self.events.append(dict(event))


class FakePartitionLimiter:
    """A partition limiter that admits every partition and remembers them."""

    def __init__(self, *, throttle: bool = False) -> None:
        self.partitions: list[Any] = []
        self._throttle = throttle

    @asynccontextmanager
    async def acquire(self, partition: Any):
        self.partitions.append(partition)
        if self._throttle:
            raise CapacityThrottled.for_partition(partition)
        yield


class FakeOutcomeRecorder:
    """The outcome recorder the capacity guard records into."""

    def __init__(self) -> None:
        self.recorded: list[tuple[Any, Any]] = []

    def record(self, partition: Any, outcome: Any) -> None:
        self.recorded.append((partition, outcome))


def execution_caller(
    *,
    principal_kind: str = "human",
    delegated: bool = False,
    scopes: frozenset[str] = frozenset({"mcp:delegate"}),
) -> VerifiedCaller:
    """The verified caller of every execution test: delegation scope by default."""
    return VerifiedCaller(
        principal="caller-a",
        tenant="tenant-a",
        effective_scopes=scopes,
        engine_claims={
            "principal": "caller-a",
            "tenant": "tenant-a",
            "scopes": sorted(scopes),
            "policy_version": "rev-1",
            "delegation": delegated,
        },
        principal_kind=principal_kind,
        authenticated=True,
        delegated=delegated,
        credential_kind="session",
        policy_revision="rev-1",
        request_id="request:tenant-a:caller-a",
        session=SimpleNamespace(),
    )


def _registry() -> Any:
    from arbora.api.ops.registry_factory import get_registry

    return get_registry()


def invoke_services(
    composed: dict[str, Any], audit: FakeAuditServices
) -> InvokeServices:
    """The real invoke pipeline whose runtime dispatches ``fleet.call``.

    The runtime binds the same composed services the handler reads, so the
    fleet call's capacity guard and gateway are the test's own; the audit
    preflight and write record into ``audit``.
    """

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

    nested = {
        "commands.execute": handle_commands_execute,
        "fleet.call": handle_fleet_call,
        "fleet.catalog.search": handle_fleet_operation,
    }

    async def dispatch(op: Any, params: Any, context: Any) -> Any:
        handler = nested.get(op.id)
        if handler is None:
            raise AssertionError(f"unexpected nested operation {op.id}")
        return await handler(context, params, op)

    runtime = SimpleNamespace(
        service_scopes=frozenset(),
        bindings=composed,
        verify_current=verify_current,
        as_caller=as_caller,
        as_service=as_service,
        check_subject_access=check_subject_access,
        dispatch=dispatch,
    )
    return InvokeServices(
        config=RuntimeConfig(),
        registry=_registry(),
        runtime=runtime,
        plans=SimpleNamespace(
            issue=AsyncMock(return_value="plan:issued"),
            validate=AsyncMock(),
            consume=AsyncMock(),
        ),
        policy_gate=PolicyGate(mode="none"),
        schema_validate=lambda _ref, params: params,
        audit_preflight=audit.audit_preflight,
        audit_write=audit.audit_write,
        effects=SimpleNamespace(
            reserve=AsyncMock(
                return_value=EffectReservation(
                    "reservation:one", ReservationState("acquired")
                )
            ),
            complete=AsyncMock(),
        ),
        external_effect_operations=frozenset({"fleet.call"}),
        fleet_effect=composed["fleet_gateway"].effect,
    )


def _given_audit(audit: FakeAuditServices | None) -> FakeAuditServices:
    """The test's audit recorder, or a fresh one."""
    return FakeAuditServices() if audit is None else audit


def _given_caller(caller: VerifiedCaller | None) -> VerifiedCaller:
    """The test's caller, or the default delegating human."""
    return execution_caller() if caller is None else caller


def execution_context(
    *,
    gateway: FakeGateway,
    audit_services: FakeAuditServices | None = None,
    caller: VerifiedCaller | None = None,
    **services: Any,
) -> SimpleNamespace:
    """The request context the handler accepts: caller, services, digest.

    ``operation_services`` is the real pipeline (see :func:`invoke_services`);
    its audit records into ``audit_services`` (a fresh one when omitted).
    """
    composed: dict[str, Any] = {"fleet_gateway": gateway, **services}
    return SimpleNamespace(
        caller=_given_caller(caller),
        client=SimpleNamespace(),
        owner="principal:caller-a",
        service_identity=False,
        services=composed,
        idempotency_key="key-1",
        fleet_decision=None,
        registry_digest="sha256:" + "a" * 64,
        operation_services=invoke_services(composed, _given_audit(audit_services)),
        surface="",
    )


def approved(*writes: tuple[str, str, dict[str, Any]]) -> list[ApprovedWrite]:
    """The approved write list a confirmed run carries (ARBORA-PTE-R005)."""
    from arbora.core.claims import params_digest

    return [
        ApprovedWrite(server=server, tool=tool, args_digest=params_digest(arguments))
        for server, tool, arguments in writes
    ]
