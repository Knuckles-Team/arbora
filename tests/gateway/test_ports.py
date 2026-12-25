"""Live-path tests for the G1 gateway to G2 application boundary."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.host_caches import build_host_caches


class _Application:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute_tool(self, tool: str, /, **kwargs: Any) -> Any:
        self.calls.append((tool, kwargs))
        return {"tool": tool, **kwargs}

    async def invoke_operation(
        self,
        op_id: str,
        params: Mapping[str, Any],
        /,
        *,
        request: Any,
        idempotency_key: str | None = None,
    ) -> Any:
        self.calls.append((op_id, dict(params)))
        return {"op": op_id, "key": idempotency_key}

    def engine(self) -> object:
        return self

    def ensure_tools_registered(self) -> None:
        return None

    def decide_approval(self, approval_id: str, decision: str) -> dict[str, str]:
        return {"approval_id": approval_id, "decision": decision}

    def mount_rest_routes(self, app: Any, *, prefix: str) -> None:
        app.append(prefix)

    def remote_oauth_grant_bindings(self, actor: Any) -> tuple[Any, ...]:
        return ()

    def toggle_states_batch(
        self, engine: Any, items: Sequence[tuple[str, str]]
    ) -> Mapping[tuple[str, str], bool]:
        return dict.fromkeys(items, True)


@pytest.mark.spec("ARBORA-OPS-R039.7")
@pytest.mark.asyncio
async def test_invoke_operation_runs_the_invoke_pipeline_as_the_request_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from arbora.api.invoke import pipeline
    from arbora.mcp_server.composition import NativeGatewayApplication
    from arbora.security.operation_result import OpError, OpResult

    caller = object()
    seen: list[Any] = []

    class Authenticator:
        async def authenticate(self, request: Any) -> Any:
            seen.append(request)
            return caller

    answers: list[Any] = [OpResult(value={"ok": 1}), OpError("NOT_FOUND")]

    async def fake_invoke(
        op_id: str, params: Any, who: Any, surface: Any, **kw: Any
    ) -> Any:
        seen.append((op_id, dict(params), who, surface.value, kw["idempotency_key"]))
        return answers.pop(0)

    monkeypatch.setattr(pipeline, "invoke", fake_invoke)
    invocation = SimpleNamespace(authenticator=Authenticator(), services="services")
    application = NativeGatewayApplication(
        invocation,  # type: ignore[arg-type]
        fleet=None,  # type: ignore[arg-type]
        engine_provider=lambda: None,
        caches=build_host_caches(RuntimeConfig()),
    )
    value = await application.invoke_operation(
        "ingest.sources.list", {}, request="req", idempotency_key="k"
    )
    assert value == {"ok": 1}
    assert seen == ["req", ("ingest.sources.list", {}, caller, "http", "k")]
    with pytest.raises(pipeline.OperationRefused) as refused:
        await application.invoke_operation("ingest.sources.list", {}, request="req")
    assert refused.value.code == "NOT_FOUND"
    bare = NativeGatewayApplication(
        None,
        fleet=None,  # type: ignore[arg-type]
        engine_provider=lambda: None,
        caches=build_host_caches(RuntimeConfig()),
    )
    with pytest.raises(pipeline.OperationRefused):
        await bare.invoke_operation("x", {}, request="req")


@pytest.mark.spec("ARBORA-OPS-R039.7")
@pytest.mark.asyncio
async def test_a_held_operation_is_refused_with_the_plan_of_exactly_this_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate holds the call; its preview makes the plan, once for the same call."""
    from types import SimpleNamespace

    from arbora.api.invoke import pipeline
    from arbora.api.invoke.autonomy import HINT_PREVIEW
    from arbora.mcp_server.composition import NativeGatewayApplication
    from arbora.security.operation_result import OpError, OpResult

    caller = SimpleNamespace(tenant="t", principal="person")
    asked: list[tuple[bool, str | None]] = []
    details: dict[bool, dict[str, Any]] = {
        False: {"hint": HINT_PREVIEW},
        True: {"plan_ref": "arbora_plan:1", "expires_at_ms": 1_900_000_000_000},
    }

    async def gate(*_call: Any, **kw: Any) -> Any:
        asked.append((kw["require_plan"], kw["plan_ref"]))
        held = OpError("CONFIRMATION_REQUIRED", details[kw["require_plan"]])
        return {None: held}.get(kw["plan_ref"], OpResult(value="done"))

    class Authenticator:
        async def authenticate(self, request: Any) -> Any:
            return caller

    monkeypatch.setattr(pipeline, "invoke", gate)
    application = NativeGatewayApplication(
        SimpleNamespace(authenticator=Authenticator(), services="services"),  # type: ignore[arg-type]
        fleet=None,  # type: ignore[arg-type]
        engine_provider=lambda: None,
        caches=build_host_caches(RuntimeConfig()),
    )

    async def sync(key: str, plan: str | None = None) -> Any:
        return await application.invoke_operation(
            "x", {}, request="req", idempotency_key=key, plan_ref=plan
        )

    for key in ("first", "second"):
        with pytest.raises(pipeline.OperationRefused) as refused:
            await sync(key)
        assert refused.value.details["plan_ref"] == "arbora_plan:1"
    assert asked == [(False, None), (True, None), (False, None)]
    assert await sync("third", "arbora_plan:1") == "done"
