"""A fake workspace host and callers for the served workspace operations (ARBORA-OPS-R946)."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import AnonymousCaller
from arbora.api.ops import workspace

OPS = {op.id: op for op in workspace.operations()}

WORKSPACE = {
    "schema_version": 1,
    "workspace_id": "ws-1",
    "name": "demo",
    "location": "local",
    "state": "Open",
    "trust": "Trusted",
    "owner": "person:one",
}


class FakeHost:
    """Records every call; answers from ``answers`` (a record, or an exception to raise)."""

    def __init__(self, **answers: Any) -> None:
        self.answers: dict[str, Any] = {"workspace_get": WORKSPACE, **answers}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def _answer(self, side: str, tool: str, arguments: Mapping[str, Any]) -> Any:
        self.calls.append((side, tool, dict(arguments)))
        answer = self.answers.get(tool)
        if isinstance(answer, BaseException):
            raise answer
        if answer is None:
            raise OperationRefused("HOST_CONTRACT_UNSUPPORTED")
        return answer(arguments) if callable(answer) else answer

    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        return await self._answer("host", tool, arguments)

    async def call_manager(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        return await self._answer("manager", tool, arguments)


def caller(
    *scopes: str, tenant: str = "tenant:one", principal: str = "person:one"
) -> Any:
    return SimpleNamespace(
        tenant=tenant,
        principal=principal,
        effective_scopes=frozenset(scopes),
        principal_kind="human",
        engine_claims={},
    )


def anonymous() -> AnonymousCaller:
    return AnonymousCaller(
        principal="anonymous",
        tenant="local",
        effective_scopes=frozenset({"workspace:read", "workspace:write"}),
        engine_claims={},
        principal_kind="anonymous",
        authenticated=False,
        delegated=False,
        credential_kind="anonymous",
        policy_revision="p",
    )


def context(host: FakeHost, who: Any, **services: Any) -> Any:
    return SimpleNamespace(
        caller=who,
        services={"workspace_host": host, **services},
        idempotency_key="key-1",
        client=None,
    )


async def run(ctx: Any, op_id: str, params: Mapping[str, Any]) -> Any:
    return await workspace.handle_workspace_op(ctx, params, OPS[op_id])


async def refusal(awaitable: Any) -> OperationRefused:
    try:
        await awaitable
    except OperationRefused as refused:
        return refused
    raise AssertionError("the call was not refused")
