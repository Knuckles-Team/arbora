"""Shared stand-ins for the composed-execution tests (ARBORA-PTE family).

One fake fleet gateway with admitted items, one request context the handler
accepts, fake audit services and fake capacity ports -- the same direct-handler
shapes :mod:`tests.api._ops_support` builds for the ops modules, for the six
execution test modules named by the family's test spec.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from arbora.api.domain.fleet.throttle_service import CapacityThrottled
from arbora.api.invoke.pipeline_services import FleetCallDecision
from arbora.api.registry import Confirm, Effect, Executor, PrincipalRule


@dataclass
class FakeTool:
    """One admitted fleet item: its effect, its result, or its refusals."""

    effect: Effect = Effect.READ
    result: Any = field(default_factory=lambda: {"value": 1})
    decision_error: Exception | None = None
    call_error: Exception | None = None


class FakeGateway:
    """A fleet gateway stand-in: admission at ``effect()``, calls at ``call()``."""

    def __init__(self, tools: dict[tuple[str, str], FakeTool]) -> None:
        self.tools = tools
        self.calls: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
        self.effect_calls: list[tuple[str, str]] = []
        self.on_call_done: Any = None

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
            confirm=Confirm.NONE,
            principals=PrincipalRule.ANY,
            executor=Executor.CALLER,
            required_scopes=frozenset(),
            executor_scopes=frozenset(),
            subject_id=None,
            credential_mode="caller",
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
        if self.on_call_done is not None:
            self.on_call_done(server, tool)
        return item.result


class FakeAuditServices:
    """The hosted audit services: preflight reserves, write records the event."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def audit_preflight(self, event: Any, audit_class: Any, caller: Any) -> str:
        return "audit-ref-1"

    async def audit_write(
        self, event: dict[str, Any], audit_class: Any, caller: Any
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


def execution_context(
    *, gateway: FakeGateway, audit_services: Any = None, **services: Any
) -> SimpleNamespace:
    """The request context the handler accepts: caller, services, digest."""
    composed: dict[str, Any] = {"fleet_gateway": gateway}
    composed.update(services)
    caller = SimpleNamespace(
        tenant="tenant-a",
        principal="caller-a",
        session=SimpleNamespace(),
        effective_scopes=frozenset({"mcp:delegate"}),
        policy_revision="rev-1",
    )
    return SimpleNamespace(
        caller=caller,
        client=SimpleNamespace(),
        owner="principal:caller-a",
        service_identity=False,
        services=composed,
        idempotency_key="key-1",
        fleet_decision=None,
        registry_digest="sha256:" + "a" * 64,
        operation_services=audit_services,
        surface="",
    )
