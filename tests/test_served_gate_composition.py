"""The served composition binds the gate question and the promotion pipeline read.

``compose_served_invocation`` passes ``gate_send`` to the invoke services and binds
``promotion_ci_tool`` for the promotion handlers (ARBORA-OPS-R918.2,
ARBORA-DEPLOY-R017.23). A request through the served services reaches the engine
gate question, after the one-time default-rule seed of the tenant.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from types import MappingProxyType
from typing import Any

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.api.invoke.gate_class import NO_APPROVAL, STRICT_DEFAULT, resolve_gate
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.process_send import process_sender
from arbora.mcp_server.served_invocation import (
    _promotion_ci_tool,
    compose_served_invocation,
    refused_fleet_effect,
)
from arbora.security import request_identity
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.key_cache import JwksCache
from tests.test_served_operation_api import FakeClient, FakePool

CI_TOOL = {"server": "ci", "tool": "ci_status"}


class GateClient(FakeClient):
    """The engine fake answering the approval gate question from a table."""

    def __init__(self, answers: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self.answers = answers

    def _answer(self, method: str, params: Any) -> Any:
        """The engine's answer to a question this fake serves from its own table."""
        if method == "GetNodePropertiesBatch":
            # The default-rule seed reads its markers: every one is already there.
            return [
                [node_id, {"type": "ApprovalRuleSeed"}]
                for node_id in params["node_ids"]
            ]
        return self.answers[params["request"]["operation"]]

    async def _send(
        self, method: str, params: Any, graph: str | None, **kw: Any
    ) -> Any:
        if method not in {"GetNodePropertiesBatch", "ApprovalGateResolve"}:
            return await super()._send(method, params, graph, **kw)
        self.sent.append((method, params, graph))
        return self._answer(method, params)


def _declare(monkeypatch: pytest.MonkeyPatch, *, present: bool) -> None:
    """The structural double of an engine that declares the gate method."""
    import medulla.generated as generated
    from medulla.generated import _runtime

    for module in (generated, _runtime):
        ids = frozenset(module.METHOD_IDS) - {"ApprovalGateResolve"}
        monkeypatch.setattr(
            module, "METHOD_IDS", ids | ({"ApprovalGateResolve"} if present else set())
        )


def _compose(
    client: GateClient,
    monkeypatch: pytest.MonkeyPatch,
    bindings: Mapping[str, Any] = MappingProxyType({}),
) -> Any:
    _declare(monkeypatch, present=True)
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:fixture")
    actor = ActorContext(
        actor_id="person:one",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=("kg:read",),
        credential_expires_at=int(time.time()) + 3600,
        used_by=SessionUse.REQUEST,
    )
    process = request_identity.mint_graph_session(actor, RuntimeConfig())
    return compose_served_invocation(
        config=RuntimeConfig(),
        keys=JwksCache(RuntimeConfig()),
        pool=FakePool(client),
        graph=process.graph,
        process_session=lambda: process,
        action_policies=ActionPolicies(),
        bindings=dict(bindings),
        fleet_effect=refused_fleet_effect,
        promotion_ci_tool=CI_TOOL,
    )


# spec: ARBORA-OPS-R918.2
def test_served_services_read_the_gate_from_the_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = GateClient(
        {
            "pay.invoice": {
                "gate": "single",
                "gate_class": "money_movement",
                "approver_roles": ["finance"],
                "expires_after_ms": 30_000,
            },
            "free.op": {"gate": "none", "gate_class": None, "approver_roles": []},
            "open.op": {"gate": "unresolved", "gate_class": None, "approver_roles": []},
        }
    )
    services = _compose(client, monkeypatch).services

    async def gate(op: str) -> Any:
        return await resolve_gate(services.gate_reader, op, "tenant:one")

    paid = asyncio.run(gate("pay.invoice"))
    assert (paid.gate_class, paid.approver_roles, paid.source) == (
        "money_movement",
        ("finance",),
        "engine",
    )
    assert asyncio.run(gate("free.op")) == NO_APPROVAL
    assert asyncio.run(gate("open.op")) == STRICT_DEFAULT
    # The default-rule seed asks once for the tenant, ahead of its first gate question,
    # and never again. A rule that was found is asked once more: who wrote it.
    assert [m for m, *_ in client.sent] == [
        "GetNodePropertiesBatch",
        "ApprovalGateResolve",
        "GetNodePropertiesBatch",
        *["ApprovalGateResolve"] * 2,
    ]


# spec: ARBORA-DEPLOY-R017.23
def test_served_composition_binds_the_promotion_pipeline_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services = _compose(GateClient({}), monkeypatch).services
    assert services.runtime.bindings["promotion_ci_tool"] == CI_TOOL

    monkeypatch.setenv("ARBORA_PROMOTION_CI_SERVER", "ci")
    monkeypatch.setenv("ARBORA_PROMOTION_CI_TOOL", "ci_status")
    assert _promotion_ci_tool() == CI_TOOL
    monkeypatch.delenv("ARBORA_PROMOTION_CI_SERVER")
    assert _promotion_ci_tool() is None


@pytest.mark.spec("ARBORA-OPS-R918.2")
def test_a_question_inside_an_operation_is_asked_as_the_process() -> None:
    """The engine hides the rules from the caller, so the caller's name finds none."""
    asker: ContextVar[str] = ContextVar("asker", default="process")

    class Shared:
        async def _send(self, *_args: Any, **_named: Any) -> str:
            return asker.get()

    class Pool:
        @asynccontextmanager
        async def bind(self, context: str, _graph: str) -> AsyncIterator[Shared]:
            token = asker.set(context)
            try:
                yield Shared()
            finally:
                asker.reset(token)

    async def inside_an_operation() -> tuple[str, str]:
        asker.set("caller")
        send = process_sender(Pool(), lambda tenant: f"process of {tenant}", "g")
        question = {"request": {"operation": "x"}}
        return await send("ApprovalGateResolve", question, "t"), asker.get()

    assert asyncio.run(inside_an_operation()) == ("process of t", "caller")
