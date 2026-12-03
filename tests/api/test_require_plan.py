"""A caller may require a plan on any write (ARBORA-OPS-R007.3)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from arbora.api.http.app import create_api_application
from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.invoke import invoke
from arbora.api.mcp.caller import caller_from_session
from arbora.api.mcp.verbs import MCPProjection, dispatch_verb
from arbora.api.registry import Effect, Registry, Surface, Verb
from arbora.core.settings import RuntimeConfig
from arbora.observability.state import SubsystemWindows
from tests.a2a.test_operation_bridge import session
from tests.api.test_invoke_contract import operation, setup_services

pytestmark = pytest.mark.spec("ARBORA-OPS-R007.3")

SCOPES = frozenset({"example:write", "example:read"})
WRITE = operation()
READ = operation(
    id="example.read",
    verb=Verb.ASK,
    effect=Effect.READ,
    scopes=frozenset({"example:read"}),
)


def _stack() -> tuple[Any, Any, Any]:
    services, runtime, *_ = setup_services(WRITE, registry=Registry([WRITE, READ]))
    caller = caller_from_session(session(SCOPES), credential_kind="bearer")
    return services, runtime, caller


async def _http(
    services: Any, caller: Any, op_id: str, body: dict[str, Any], **headers: str
) -> httpx.Response:
    auth = AmbientHTTPAuthenticator(session_for_request=lambda _: caller.session)

    async def authenticate(request: Any) -> Any:
        return caller

    async def visible(operation: Any, verified: Any) -> bool:
        return True

    auth.authenticate = authenticate  # type: ignore[method-assign]
    app = create_api_application(
        services=services,
        authenticator=auth,
        invoke=invoke,
        visibility=visible,
        config=RuntimeConfig(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fixture"
    ) as client:
        return await client.post(f"/ops/{op_id}", json=body, headers=headers)


def _projection(services: Any, caller: Any) -> MCPProjection:
    return MCPProjection(
        services.registry,
        services,
        SimpleNamespace(scope_ref=lambda *args, **kwargs: "scope"),
        lambda: caller,
        services.policy_gate,
        invoke,
        windows=SubsystemWindows(),
    )


async def test_require_plan_previews_a_write_over_the_pipeline_and_executes_once() -> (
    None
):
    services, runtime, caller = _stack()
    preview = await invoke(
        WRITE.id,
        {},
        caller,
        Surface.HTTP,
        services=services,
        idempotency_key="key-1",
        require_plan=True,
    )
    assert preview.code == "CONFIRMATION_REQUIRED" and not runtime.calls
    ref = preview.details["plan_ref"]
    done = await invoke(
        WRITE.id,
        {},
        caller,
        Surface.HTTP,
        services=services,
        plan_ref=ref,
        require_plan=True,
    )
    # A plan reference without the control is a mismatch: nothing runs.
    stray = await invoke(
        WRITE.id, {}, caller, Surface.HTTP, services=services, plan_ref="stray"
    )
    assert stray.code == "PLAN_MISMATCH"
    assert done.code != "CONFIRMATION_REQUIRED" and len(runtime.calls) == 1
    # Without the control a plain write is unchanged: it runs at once.
    plain = await invoke(
        WRITE.id, {}, caller, Surface.HTTP, services=services, idempotency_key="key-2"
    )
    assert plain.code != "CONFIRMATION_REQUIRED" and len(runtime.calls) == 2


async def test_require_plan_on_a_read_refuses_before_dispatch() -> None:
    services, runtime, caller = _stack()
    refused = await invoke(
        READ.id, {}, caller, Surface.HTTP, services=services, require_plan=True
    )
    assert refused.code == "INVALID_ARGUMENT" and not runtime.calls


async def test_http_body_control_previews_then_runs_under_the_plan() -> None:
    services, runtime, caller = _stack()
    preview = await _http(
        services, caller, WRITE.id, {"require_plan": True}, **{"idempotency-key": "k"}
    )
    body = preview.json()["error"]
    assert body["code"] == "CONFIRMATION_REQUIRED" and not runtime.calls
    ref = body["details"]["plan_ref"]
    done = await _http(
        services, caller, WRITE.id, {"require_plan": True}, **{"arbora-plan-ref": ref}
    )
    assert done.status_code == 200 and len(runtime.calls) == 1
    read = await _http(services, caller, READ.id, {"require_plan": True})
    assert read.json()["error"]["code"] == "INVALID_ARGUMENT"
    bad = await _http(services, caller, WRITE.id, {"require_plan": "yes"})
    assert bad.json()["error"]["code"] == "INVALID_ARGUMENT"


async def test_mcp_intent_tool_passes_the_control_through() -> None:
    services, runtime, caller = _stack()
    projection = _projection(services, caller)
    preview = await dispatch_verb(
        "write",
        projection,
        op=WRITE.id,
        params={},
        idempotency_key="k",
        require_plan=True,
    )
    assert preview["meta"]["plan"]["op"] == WRITE.id and not runtime.calls
    ref = preview["meta"]["plan"]["plan_ref"]
    done = await dispatch_verb(
        "write",
        projection,
        op=WRITE.id,
        params={},
        plan_ref=ref,
        require_plan=True,
    )
    assert done.get("ok") is not False and len(runtime.calls) == 1
