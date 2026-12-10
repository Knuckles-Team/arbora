"""ARBORA-PTE-R007: the run-scoped door credential.

T-007/T-016: the door mints one credential per run on behalf of the caller.
Only that credential, before its expiry and before disposal, reaches the
run's gate, and only as the caller over the admitted set; every other request
refuses ``UNAUTHENTICATED`` and reaches nothing. The credential reaches the
script only through its environment -- never argv, the script file or a
record -- and after disposal nothing answers.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest

from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.api.registry import Effect
from arbora.execution.run_door import CREDENTIAL_VARIABLE, RunDoor
from tests._execution_support import (
    FakeAuditServices,
    FakeGateway,
    FakeTool,
    execution_context,
)

pytestmark = pytest.mark.spec("ARBORA-PTE-R007")

_OP = composed_execution.operations()[0]


async def _post(door_socket: str, authorization: str | None) -> tuple[int, Any]:
    reader, writer = await asyncio.open_unix_connection(door_socket)
    body = json.dumps({"tool": "srv/read_a", "arguments": {"q": 1}}).encode()
    head = f"POST /call HTTP/1.1\r\ncontent-length: {len(body)}\r\n"
    if authorization is not None:
        head += f"authorization: {authorization}\r\n"
    writer.write(head.encode() + b"\r\n" + body)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    status = int(raw.split(b" ", 2)[1])
    return status, json.loads(raw.split(b"\r\n\r\n", 1)[1])


async def test_the_run_credential_is_bound_scoped_and_revoked_at_disposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    reached: list[tuple[str, dict[str, Any]]] = []

    async def gate(name: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
        reached.append((name, arguments))
        return {"ok": True, "result": "governed"}

    door = RunDoor(
        gate, wall_time_ms=2_000, launch_ms=10_000, max_calls=8, clock=lambda: now[0]
    )
    variables = await door.open()
    address, credential = str(door.socket_path), variables[CREDENTIAL_VARIABLE]
    assert set(variables) == {CREDENTIAL_VARIABLE}
    try:
        assert (await _post(address, None))[0] == 401
        assert (await _post(address, "Bearer wrong-credential"))[0] == 401
        assert (await _post(address, f"Basic {credential}"))[0] == 401
        assert reached == []
        # A slow sandbox launch past the wall time never expires an unused
        # credential: its wall time counts from its first use.
        now[0] += 5.0
        status, answer = await _post(address, f"Bearer {credential}")
        assert (status, answer) == (200, {"ok": True, "result": "governed"})
        assert reached == [("srv/read_a", {"q": 1})]
        # Past the run's wall time the same credential reaches nothing.
        now[0] += 2.0
        status, answer = await _post(address, f"Bearer {credential}")
        assert (status, answer["code"]) == (401, "UNAUTHENTICATED")
        assert len(reached) == 1
    finally:
        await door.close()
    # Revoked at disposal: nothing listens for it any more.
    with pytest.raises(OSError):
        await _post(address, f"Bearer {credential}")

    # Through the operation: the script holds the credential only in its
    # environment, every call it makes is the caller's, and the credential
    # is dead once the run has been disposed.
    opened: list[str] = []

    class RecordingDoor(RunDoor):
        async def open(self) -> dict[str, str]:
            variables = await super().open()
            opened.append(str(self.socket_path))
            return variables

    monkeypatch.setattr(composed_execution, "RunDoor", RecordingDoor)
    gateway = FakeGateway({("srv", "read_a"): FakeTool(effect=Effect.READ)})
    audit = FakeAuditServices()
    context = execution_context(gateway=gateway, audit_services=audit)
    program = (
        "import os, sys\n"
        "secret = os.environ['ARBORA_RUN_CREDENTIAL']\n"
        "await call_tool('srv/read_a', {'q': 1})\n"
        "with open('code_step.py') as script:\n"
        "    in_script = secret in script.read()\n"
        "return {\n"
        "    'door': os.environ['ARBORA_DOOR_SOCKET'],\n"
        "    'credential': secret,\n"
        "    'in_argv': any(secret in arg for arg in sys.argv),\n"
        "    'in_script': in_script,\n"
        "}\n"
    )
    outcome = await handle_execution_run(
        context,
        ProgramRunParams(program=program, tool_names=["srv/read_a"]).model_dump(
            mode="json"
        ),
        _OP,
    )
    seen = outcome["value"]["result"]
    assert (seen["in_argv"], seen["in_script"]) == (False, False)
    assert seen["credential"] not in json.dumps(outcome["value"]["tool_calls"])
    assert gateway.calls[0][0:3] == ("srv", "read_a", {"q": 1})
    fleet_events = [e for e in audit.events if e["op"] == "fleet.call"]
    assert [(e["principal"], e["tenant"]) for e in fleet_events] == [
        ("caller-a", "tenant-a")
    ]
    # The script sees the door only at its bind-mounted path; on the host the
    # run's socket is gone once the run has been disposed.
    assert seen["door"] == "/run/door.sock"
    assert len(opened) == 1
    with pytest.raises(OSError):
        await _post(opened[0], f"Bearer {seen['credential']}")


async def test_the_run_credential_is_never_valid_past_its_cap_from_issuance() -> None:
    """Launch bound plus wall time from issuance caps the credential, used or not."""
    now = [100.0]

    async def gate(name: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
        return {"ok": True, "result": name}

    door = RunDoor(
        gate, wall_time_ms=2_000, launch_ms=1_000, max_calls=8, clock=lambda: now[0]
    )
    variables = await door.open()
    address, credential = str(door.socket_path), variables[CREDENTIAL_VARIABLE]
    try:
        # First use late in the launch bound: its own wall time would run to
        # 104.5, but the cap from issuance (100 + 1 + 2) ends it at 103.
        now[0] = 102.5
        assert (await _post(address, f"Bearer {credential}"))[0] == 200
        now[0] = 103.0
        status, answer = await _post(address, f"Bearer {credential}")
        assert (status, answer["code"]) == (401, "UNAUTHENTICATED")
    finally:
        await door.close()

    unused = RunDoor(
        gate, wall_time_ms=2_000, launch_ms=1_000, max_calls=8, clock=lambda: now[0]
    )
    now[0] = 200.0
    variables = await unused.open()
    try:
        # Never used, never disposed in time: past the cap it reaches nothing.
        now[0] = 203.0
        status, answer = await _post(
            str(unused.socket_path), f"Bearer {variables[CREDENTIAL_VARIABLE]}"
        )
        assert (status, answer["code"]) == (401, "UNAUTHENTICATED")
    finally:
        await unused.close()
