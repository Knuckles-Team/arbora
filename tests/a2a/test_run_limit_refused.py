"""No run starts with a limit that this version does not hold (ARBORA-A2A-R034)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from arbora.a2a import mcp as a2a_mcp
from arbora.a2a.application import create_a2a_application
from arbora.a2a.service import A2AService
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import agents, schedules
from arbora.core.a2a_errors import A2ARunLimitNotEnforced
from arbora.core.run_limit_fields import RUN_LIMIT_FIELDS
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.key_cache import JwksCache
from arbora.security.process_authority import ProcessAuthority
from tests.a2a._service_support import HEADERS, CapabilityRouter, RecordingAuthority
from tests.a2a.test_application import Authenticator
from tests.a2a.test_mcp import _Mcp

pytestmark = pytest.mark.spec("ARBORA-A2A-R034")

_CODE = "RUN_LIMIT_NOT_ENFORCED"
_FIELDS = sorted(RUN_LIMIT_FIELDS)


def _camel(field: str) -> str:
    head, *rest = field.split("_")
    return head + "".join(part.title() for part in rest)


#: Every field with a value, and other spellings and empty values of one that names it.
_NAMED: list[tuple[str, str, Any]] = [
    *[(field, field, "x") for field in _FIELDS],
    *[(field, _camel(field), ["x"]) for field in _FIELDS],
    ("tool_allowlist", "tool_allowlist", []),
    ("tool_allowlist", "tool-allowlist", None),
    ("scope_ceiling", "Scope_Ceiling", {}),
    ("role_instance_id", " role_instance_id ", ""),
]


class _Untouched(CapabilityRouter):
    """A router that fails the test when a refused message is routed."""

    async def route(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a refused message is routed nowhere")


def _service(**ports: Any) -> tuple[A2AService, RecordingAuthority]:
    authority: Any = RecordingAuthority()
    service = A2AService(
        authority=authority, router=_Untouched(), config=RuntimeConfig(), **ports
    )
    return service, authority


def _message(key: str, value: Any, **extra: Any) -> dict[str, Any]:
    return {
        "role": "user",
        "messageId": "message-1",
        "parts": [{"kind": "text", "text": "do work"}],
        "metadata": {key: value},
        **extra,
    }


def test_the_five_limits_are_known() -> None:
    assert set(_FIELDS) == {
        "assistant_profile_ref",
        "delegated_grants",
        "role_instance_id",
        "scope_ceiling",
        "tool_allowlist",
    }


@pytest.mark.parametrize("method", ["message/send", "message/stream"])
@pytest.mark.parametrize(("field", "key", "value"), _NAMED)
def test_the_a2a_door_refuses_a_limit(
    method: str, field: str, key: str, value: Any
) -> None:
    service, authority = _service(streaming=SimpleNamespace())
    client = TestClient(
        create_a2a_application(service=service, authenticator=Authenticator())
    )
    params: dict[str, Any] = {"message": _message(key, value)}
    if method == "message/send":
        params["configuration"] = {"blocking": False}
    response = client.post(
        "/a2a",
        headers=HEADERS,
        json={"jsonrpc": "2.0", "id": "s", "method": method, "params": params},
    )
    error = response.json()["error"]
    assert (response.status_code, error["code"]) == (501, -32004)
    assert error["message"].startswith(_CODE)
    assert error["data"] == {"reason": _CODE, "field": field}
    assert authority.dispatched == []


@pytest.mark.parametrize("field", _FIELDS)
async def test_the_tool_door_refuses_a_limit(field: str) -> None:
    service, authority = _service()
    mcp = _Mcp()
    table = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    a2a_mcp.register_a2a_tools(
        mcp, service=service, tool_table=table, keys=JwksCache(RuntimeConfig())
    )
    with pytest.raises(A2ARunLimitNotEnforced) as refused:
        await mcp.tools["graph_a2a"](
            action="send", message=_message(field, "x"), idempotency_key="k"
        )
    assert refused.value.field == field
    assert authority.dispatched == []


@pytest.mark.parametrize("field", _FIELDS)
async def test_a_tool_task_with_a_limit_is_refused_before_its_admission(
    field: str,
) -> None:
    service, _authority = _service()
    call = {"toolTask": {"operation": "op.one", "parameters": {}}}
    message = _message(field, "x", parts=[{"kind": "data", "data": call}])
    with pytest.raises(A2ARunLimitNotEnforced):
        await service.send_message(message=message, idempotency_key="k")


def _run_context() -> Any:
    class Never:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"a refused run touches nothing, not {name}")

    return SimpleNamespace(
        caller=SimpleNamespace(session=object(), tenant="t", principal="p"),
        services={"a2a": Never()},
        idempotency_key="k",
    )


@pytest.fixture
def _bound(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext

    monkeypatch.setattr("arbora.security.session.use_session", lambda _s: nullcontext())


_RUN = next(op for op in agents.operations() if op.id == "agents.run")


@pytest.mark.usefixtures("_bound")
@pytest.mark.parametrize(("field", "key", "value"), _NAMED)
async def test_agents_run_refuses_a_limit_in_the_message(
    field: str, key: str, value: Any
) -> None:
    with pytest.raises(OperationRefused) as refused:
        await agents.handle_agent(
            _run_context(), {"message": _message(key, value)}, _RUN
        )
    assert (refused.value.code, refused.value.details) == (_CODE, {"field": field})


@pytest.mark.usefixtures("_bound")
async def test_agents_run_refuses_an_assistant_profile() -> None:
    params = {"message": {"parts": []}, "assistant_profile_ref": "p1"}
    with pytest.raises(OperationRefused) as refused:
        await agents.handle_agent(_run_context(), params, _RUN)
    assert refused.value.code == _CODE
    assert refused.value.details == {"field": "assistant_profile_ref"}


@pytest.mark.parametrize("op_id", ["schedules.create", "schedules.update"])
async def test_a_schedule_of_a_role_is_refused_before_the_engine(op_id: str) -> None:
    params = schedules.ScheduleWriteParams(
        name="n", task_kind="roles.run", spec={"role_instance_id": "inst-1"}
    ).model_dump()
    op = next(op for op in schedules.operations() if op.id == op_id)
    with pytest.raises(OperationRefused) as refused:
        await schedules.handle_schedule(object(), params, op)
    assert (refused.value.code, refused.value.details) == (
        _CODE,
        {"field": "role_instance_id"},
    )


async def test_a_message_without_a_limit_is_admitted() -> None:
    authority: Any = RecordingAuthority()
    service = A2AService(
        authority=authority, router=CapabilityRouter(), config=RuntimeConfig()
    )
    message = _message("curation", {"note": "tool_allowlist"})
    await service.send_message(message=message, idempotency_key="k")
    assert len(authority.dispatched) == 1
    assert "tool_allowlist" in json.dumps(message)
