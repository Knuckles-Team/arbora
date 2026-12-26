"""Shared fakes for tests that drive EG through generated senders.

The fake engine answers at ``client._send``, so every generated sender, model
and decoder runs for real. A subclass answers one method or ConnectorPack op
with an ``_on_<name>`` handler.
"""

from __future__ import annotations

from typing import Any

from arbora.access.action_policy import (
    ActionDecision,
    ActionRequest,
    PolicyDisposition,
    PolicyReceipt,
)
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import GraphSession
from tests.engine_wire import applied


class FakeEgEngine:
    """One fake EG transport shared by every graph view."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.graph_compute = self

    def for_graph(self, _graph: str) -> Any:
        return type("View", (), {"async_client": self})()

    async def _send(
        self, method: str, params: Any, graph: Any, *, idempotency_key: Any = None
    ) -> Any:
        op = (params or {}).get("op") if method == "ConnectorPack" else None
        name = op["op"] if isinstance(op, dict) else method
        self.calls.append((name, graph, params))
        handler = getattr(self, f"_on_{name}".replace("-", "_"), None)
        if handler is None:
            raise AssertionError(f"unexpected EG call {name}")
        return handler(params, idempotency_key)

    # Every onboarding pass ends with the catalog write: one read of the prior
    # state and one write. A test of a refused write overrides these.
    def _on_Sparql(self, _params: Any, _key: Any) -> dict[str, Any]:
        return {"rows": []}

    def _on_ApplyChangeEnvelopeDraft(self, params: Any, _key: Any) -> dict[str, Any]:
        """The catalog writer: the fake commits every change envelope."""
        return applied(params)

    def _on_AddTriples(self, _params: Any, _key: Any) -> dict[str, Any]:
        return {}


class AllowPolicy:
    """An action policy that approves every request."""

    def decide(self, request: ActionRequest) -> ActionDecision:
        return ActionDecision(
            decision="allow",
            tier="auto_notify",
            request=request,
            receipt=PolicyReceipt(
                receipt_id="action_decision:test",
                request_digest=request.digest(),
                disposition=PolicyDisposition.APPROVE,
                policy_origin="test",
            ),
        )


def service_session(tenant: str, graph: str) -> GraphSession:
    """Arbora's verified process session with the pack-import scopes."""

    return GraphSession(
        actor=ActorContext(
            actor_id="service:arbora",
            actor_type=ActorType.AUTOMATED_SERVICE,
            tenant_id=tenant,
            authenticated=True,
            used_by=SessionUse.REQUEST,
        ),
        tenant=tenant,
        scopes=frozenset({"agent:pack-control", "connector:catalog-attest"}),
        graph=graph,
        audience="arbora",
        policy_version="policy-a",
    )


class HeldActions:
    """The action policy's approval port: records what it files and grants nothing."""

    def __init__(self) -> None:
        self.filed: list[dict[str, Any]] = []

    def file(self, action: Any) -> str:
        self.filed.append(dict(action))
        return f"action_approval:{len(self.filed)}"

    def granted(self, _action: Any, *, spend: bool) -> str | None:
        return None

    def closed_digests(self) -> frozenset[str]:
        return frozenset()
