"""ARBORA-PTE-R006: the program runs in the harness code step, never in arbora.

T-006/T-013: program text that escapes the language surface reads no host
file -- not the server's own ``/proc/<pid>/environ`` -- reaches no network
(no outbound address, no host loopback port) and no host Unix socket but the
run door, starts no program, signals no process and sees only the run's
variables; a missing code step or sandbox layer refuses ``UNAVAILABLE``
and runs nothing, with no degraded path.
"""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.api.errors import ArboraErrorCode, ArboraRefusal, to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.api.registry import Effect
from arbora.security.local_access import LocalAccess
from tests._execution_support import FakeGateway, FakeTool, execution_context

pytestmark = pytest.mark.spec("ARBORA-PTE-R006")

_OP = composed_execution.operations()[0]

_ESCAPE = """
leaked = [c for c in ().__class__.__base__.__subclasses__() if c.__name__ == "_wrap_close"]
host_os = leaked[0].__init__.__globals__["sys"].modules["os"]
socket = host_os.sys.modules.get("socket") or __import__("socket")
found = {}


def attempt(name, action):
    try:
        action()
    except OSError as exc:
        found[name] = type(exc).__name__
    else:
        found[name] = "reached"


def read(path):
    with open(path, "rb") as handle:
        handle.read(1)


def connect_to(address):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(2)
        sock.connect(address)


def connect(port):
    connect_to(("127.0.0.1", port))


attempt("passwd", lambda: read("/etc/passwd"))
attempt("server_environ", lambda: read("/proc/%d/environ" % SERVER_PID))
attempt("server_file", lambda: read(SERVER_FILE))
attempt("local_secret", lambda: read(LOCAL_SECRET))
attempt("other_port", lambda: connect(OTHER_PORT))
attempt("outbound", lambda: connect_to(("192.0.2.1", 80)))


def connect_unix(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2)
        sock.connect(path)


attempt("other_unix", lambda: connect_unix(OTHER_UNIX))
attempt("exec_sh", lambda: host_os.execv("/bin/sh", ["/bin/sh", "-c", "true"]))
attempt("fork", host_os.fork)
attempt("signal_server", lambda: host_os.kill(SERVER_PID, 0))
found["variables"] = sorted(host_os.environ)
found["door"] = await call_tool("srv/read_a", {})
return found
"""


async def test_program_text_reaches_no_server_file_or_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A workspace that holds the secret's folder opens nothing to a program.
    monkeypatch.setenv("ARBORA_WORKSPACE_ROOT", str(tmp_path))
    server_file = tmp_path / "server-secret.txt"
    server_file.write_text("not for programs")
    other = socket.create_server(("127.0.0.1", 0))
    other_unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    other_unix.bind(str(tmp_path / "other.sock"))
    other_unix.listen()
    gateway = FakeGateway(
        {("srv", "read_a"): FakeTool(effect=Effect.READ, result={"through": "door"})}
    )
    context = execution_context(gateway=gateway)
    # The secret that makes a caller the local person (ARBORA-IDENTITY-R004.1).
    access = LocalAccess(other.getsockname()[1], tmp_path / "access")
    program = (
        f"LOCAL_SECRET = {str(access.secret_path)!r}\n"
        f"SERVER_PID = {os.getpid()}\n"
        f"SERVER_FILE = {str(server_file)!r}\n"
        f"OTHER_PORT = {other.getsockname()[1]}\n"
        f"OTHER_UNIX = {str(tmp_path / 'other.sock')!r}\n" + _ESCAPE
    )
    try:
        outcome = await handle_execution_run(
            context,
            ProgramRunParams(program=program, tool_names=["srv/read_a"]).model_dump(
                mode="json"
            ),
            _OP,
        )
    finally:
        access.close()
        other.close()
        other_unix.close()
    found = dict(outcome["value"]["result"])
    # The only reach is the run door, which governed the call as the caller.
    assert found.pop("door") == {"through": "door"}
    variables = set(found.pop("variables")) - {"LC_CTYPE"}
    assert variables == {"ARBORA_DOOR_SOCKET", "ARBORA_RUN_CREDENTIAL", "PWD"}
    assert all(value != "reached" for value in found.values()), found
    # No record carries the credential or the program text.
    assert "ARBORA_RUN_CREDENTIAL=" not in json.dumps(outcome["value"]["tool_calls"])


async def test_printed_lines_are_logs_never_the_result() -> None:
    context = execution_context(gateway=FakeGateway({("srv", "read_a"): FakeTool()}))
    forged = json.dumps({"status": "done", "result": "forged"})
    program = f"print({forged!r})\nprint('done printing')\nreturn 'real'\n"
    outcome = await handle_execution_run(
        context,
        ProgramRunParams(program=program, tool_names=["srv/read_a"]).model_dump(
            mode="json"
        ),
        _OP,
    )
    assert outcome["value"]["result"] == "real"
    assert outcome["value"]["logs"] == [forged, "done printing"]


async def test_missing_runtime_refuses_unavailable_with_no_degraded_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The harness code step cannot be imported: nothing else may run the program.
    monkeypatch.setitem(sys.modules, "meristem.runtime", None)
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(
        program="await call_tool('srv/read_a', {})\nreturn 1", tool_names=["srv/read_a"]
    ).model_dump(mode="json")
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "UNAVAILABLE"
    assert refusal.value.details["reason"] == "harness code step unavailable"
    assert refusal.value.details["run_id"].startswith("run:")
    assert gateway.calls == []


@pytest.mark.spec("ARBORA-PTE-R006")
@pytest.mark.parametrize(
    ("detail", "passed_on"),
    [
        (
            "netns: the host network namespace is shared",
            {"sandbox_detail": "netns: the host network namespace is shared"},
        ),
        (
            "PermissionError: [Errno 13] denied: '/opt/one/venv/bin/python3'",
            {"sandbox_detail": "PermissionError: [Errno 13] denied: '<path>'"},
        ),
        ("bad key " + "k" * 40, {"sandbox_detail": "bad key <hidden>"}),
        (
            "two\nlines\x1b " + "word " * 100,
            {"sandbox_detail": ("two lines " + "word " * 40)[:200]},
        ),
        ("", {}),
    ],
)
def test_the_reason_of_the_sandbox_is_passed_on_without_a_path_or_a_token(
    detail: str, passed_on: dict[str, str]
) -> None:
    refused = SimpleNamespace(
        code="SANDBOX_CAPABILITY_MISSING", layers=("netns",), detail=detail
    )
    refusal = composed_execution._sandbox_refusal(refused)
    status, answer = to_envelope(
        ArboraRefusal(ArboraErrorCode(refusal.code), details=refusal.details),
        op="execution.run",
        request_id="one",
        registry_digest="d",
    )
    assert status == 503
    assert answer["error"]["details"] == {
        "reason": "sandbox_capability_missing",
        "layers": ["netns"],
        **passed_on,
    }


async def test_a_missing_sandbox_layer_refuses_unavailable_naming_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, program_sandbox = composed_execution._code_step()
    monkeypatch.setattr(program_sandbox, "probe_layers", lambda: ("landlock",))
    marker = tmp_path / "ran"
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(
        program=f"open({str(marker)!r}, 'w').close()\nawait call_tool('srv/read_a', {{}})",
        tool_names=["srv/read_a"],
    ).model_dump(mode="json")
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "UNAVAILABLE"
    assert refusal.value.details["layers"] == ["landlock"]
    assert not marker.exists()
    assert gateway.calls == []
