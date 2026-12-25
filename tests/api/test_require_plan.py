"""A caller may require a plan on any write (ARBORA-OPS-R007.3)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from starlette.requests import Request
from test_invoke_contract import caller, operation, run, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.http.routes import _request_params
from arbora.api.invoke import OpResult, invoke
from arbora.api.invoke.audit import RESULT_NOT_KEPT
from arbora.api.mcp.verbs import PARAMETERS, MCPProjection, dispatch_verb
from arbora.api.registry import Effect, Registry, Surface

pytestmark = pytest.mark.spec("ARBORA-OPS-R007.3")


def _fleet_services(effect: Effect = Effect.WRITE):
    async def decide(op, params, supplied):
        return fleet_decision(effect=effect)

    return setup_services(operation(id="fleet.call"), fleet_effect=decide)


def test_require_plan_previews_a_write_fleet_call_and_executes_once_under_the_plan() -> (
    None
):
    services, runtime, _, _, _ = _fleet_services()
    preview = run(services, op_id="fleet.call", idempotency_key="k", require_plan=True)
    assert preview.code == "CONFIRMATION_REQUIRED" and not runtime.calls
    ref = preview.details["plan_ref"]
    executed = run(services, op_id="fleet.call", plan_ref=ref, require_plan=True)
    assert executed.code == "OK" and len(runtime.calls) == 1
    # The same plan does not run the effect a second time, and its result is not kept.
    again = run(services, op_id="fleet.call", plan_ref=ref, require_plan=True)
    assert (again.code, again.value) == ("OK", RESULT_NOT_KEPT)
    assert len(runtime.calls) == 1


def test_without_the_control_the_write_runs_directly() -> None:
    services, runtime, _, _, _ = _fleet_services()
    assert run(services, op_id="fleet.call", idempotency_key="k").code == "OK"
    assert len(runtime.calls) == 1


def test_a_read_with_the_control_refuses_invalid_argument() -> None:
    services, runtime, _, _, _ = _fleet_services(Effect.READ)
    refused = run(services, op_id="fleet.call", idempotency_key="k", require_plan=True)
    assert refused.code == "INVALID_ARGUMENT" and not runtime.calls
    assert "call it again without require_plan" in refused.details["reason"]
    services, runtime, _, _, _ = setup_services(operation(effect=Effect.READ))
    refused = run(services, idempotency_key="k", require_plan=True)
    assert refused.code == "INVALID_ARGUMENT" and not runtime.calls


def test_the_control_never_lowers_an_existing_gate() -> None:
    services, runtime, _, _, _ = setup_services(operation(effect=Effect.DESTRUCTIVE))
    preview = run(services, require_plan=False)
    assert preview.code == "CONFIRMATION_REQUIRED" and not runtime.calls


def test_http_takes_the_control_from_the_body() -> None:
    op = operation()

    def take(body: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        request = _FakeRequest(body)
        return asyncio.run(_request_params(cast(Request, request), op, generic=True))

    params, required = take({"subject": "a", "require_plan": True})
    assert required is True and "require_plan" not in params
    assert take({"subject": "a"}) == ({"subject": "a"}, False)
    with pytest.raises(ValueError):
        take({"require_plan": "yes"})


class _FakeRequest:
    """The slice of a POST request the body parser reads."""

    method = "POST"
    headers = {"content-type": "application/json"}

    def __init__(self, body: dict[str, Any]) -> None:
        self._raw = json.dumps(body).encode()

    async def stream(self):
        yield self._raw


def _projection(op: Any, services: Any, call: Any) -> MCPProjection:
    """The door for MCP clients over one operation."""
    from arbora.observability.state import SubsystemWindows

    door = SimpleNamespace(
        registry=Registry([op]),
        services=services,
        caller_for_request=lambda: caller(),
        policy_gate=None,
        invoke=call,
        windows=SubsystemWindows(),
        resolver=SimpleNamespace(scope_ref=lambda *a, **k: "scope"),
    )
    return cast(MCPProjection, door)


def test_an_mcp_client_confirms_with_the_call_that_the_preview_printed() -> None:
    services, runtime, _, _, _ = _fleet_services()
    door = _projection(operation(id="fleet.call"), services, invoke)
    preview = asyncio.run(
        dispatch_verb("write", door, op="fleet.call", params={}, require_plan=True)
    )
    assert preview["result"] is None and not runtime.calls
    printed = preview["meta"]["plan"]["resubmit"]
    assert "require_plan" not in printed["arguments"]
    done = asyncio.run(dispatch_verb(printed["tool"], door, **printed["arguments"]))
    assert done["ok"] is True, done
    assert len(runtime.calls) == 1


def test_mcp_verbs_pass_the_control_through() -> None:
    assert "require_plan" in PARAMETERS["properties"]
    seen: list[dict[str, Any]] = []

    async def record(op, params, current, surface, **kwargs):
        seen.append(kwargs)
        return OpResult({"ok": True})

    projection = _projection(operation(), object(), record)
    for require in (True, False):
        asyncio.run(
            dispatch_verb(
                "write",
                projection,
                op="example.write",
                params={},
                require_plan=require,
            )
        )
    assert [kw["require_plan"] for kw in seen] == [True, False]
    assert Surface.MCP
