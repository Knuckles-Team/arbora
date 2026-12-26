"""An unexpected fault leaves the A2A door with a code and a reference (ARBORA-A2A-R001)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from arbora.a2a.faults import frames_with_code
from tests.a2a.test_application import Authority, _client
from tests.a2a.test_operation_bridge import post
from tests.a2a.test_request_session_authority import fixture as operation_app

pytestmark = pytest.mark.spec("ARBORA-A2A-R001")


class _EngineFault(Exception):
    code = "ACCESS_DENIED"


def _logged_reference(error: dict[str, Any], log: str) -> None:
    assert error["code"] == -32603
    told = error["data"].get("error", error["data"])
    assert told["code"] == "INTERNAL"
    assert told["request_id"] in log
    assert "_EngineFault" in log and "ACCESS_DENIED" in log
    assert "in failing" in log
    for private in ("private text", "ACCESS_DENIED", "_EngineFault"):
        assert private not in json.dumps(error)
    assert "private text" not in log


def test_a_fault_is_answered_with_a_code_and_a_reference(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    authority = Authority()
    client = _client(authority)

    async def failing(_task_id: str) -> Any:
        raise _EngineFault("private text")

    monkeypatch.setattr(authority, "get", failing)
    response = client.post(
        "/a2a",
        headers={"Authorization": "Bearer verified"},
        json={
            "jsonrpc": "2.0",
            "id": "r-1",
            "method": "tasks/get",
            "params": {"id": authority.task.id},
        },
    )
    assert response.status_code == 500
    assert response.json()["id"] == "r-1"
    _logged_reference(response.json()["error"], caplog.text)


def test_a_fault_in_an_operation_is_answered_with_a_code_and_a_reference(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    app, *_rest = operation_app(monkeypatch)

    async def failing(*_args: Any, **_kw: Any) -> Any:
        raise _EngineFault("private text")

    monkeypatch.setattr("arbora.api.invoke.pipeline.invoke", failing)
    response = post(app)
    assert response.status_code == 500
    _logged_reference(response.json()["error"], caplog.text)


def test_a_fault_in_a_stream_ends_it_with_an_error_frame(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def failing() -> AsyncGenerator[bytes]:
        yield b"data: first\n\n"
        raise _EngineFault("private text")

    async def read() -> list[bytes]:
        return [frame async for frame in frames_with_code("r-2", failing())]

    first, last = asyncio.run(read())
    assert first == b"data: first\n\n"
    body = json.loads(last.removeprefix(b"data: "))
    assert body["id"] == "r-2"
    _logged_reference(body["error"], caplog.text)
