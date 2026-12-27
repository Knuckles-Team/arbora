"""A stop signal ends arbora in every phase of its start (ARBORA-HOST-R048)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _free_port

pytestmark = pytest.mark.spec("ARBORA-HOST-R048")

#: The exit status of a process that ends on SIGTERM in order.
STOPPED = 128 + signal.SIGTERM
#: Arbora must be gone after this time; an orchestrator kills it after 30 seconds.
STOP_LIMIT_S = 15.0
#: The engine closes its store after arbora has ended, inside the time of the orchestrator.
ENGINE_LIMIT_S = 30.0
START_LIMIT_S = 240.0

#: The start with its marks in the log, through the function behind the `arbora` command.
_START = """
import logging, sys
from types import SimpleNamespace
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
from arbora.observability import boot_phases
def shown(text, *values):
    print(text % values, file=sys.stderr, flush=True)
boot_phases._logger = SimpleNamespace(debug=shown, info=shown)
from arbora.console import main
main()
"""

#: The engine process exists and does not answer yet.
ENGINE_SPAWNED = "engine spawned"
#: Every phase of the start, named by the log line that opens it.
PHASES = (
    "boot mark main_entered",
    "boot mark host_context_built",
    ENGINE_SPAWNED,
    "boot mark engine_bootstrap_started",
    "boot mark engine_bootstrap_done",
    "boot mark base_graphs_ensured",
    "boot mark catalog_compose_started",
    "boot mark catalog_compose_done",
    "boot mark serving",
)

_HOOKS = """
import atexit, sys, time
from arbora import console
atexit.register(lambda: print("exit hooks ran", flush=True))
console._hear_the_stop_signal()
print("starting", flush=True)
time.sleep(60)
"""


_IN_A_DESTRUCTOR = """
import atexit, os, signal, sys, time
from arbora import console
atexit.register(lambda: print("exit hooks ran", flush=True))
console._hear_the_stop_signal()
class Cleaned:
    def __del__(self):
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.01)
Cleaned()
print("starting", flush=True)
time.sleep(60)
"""


def test_a_stop_that_comes_while_an_object_is_cleaned_up_is_not_lost() -> None:
    """Python drops an exception of a destructor, so the first signal ends nothing."""
    ended = subprocess.run(
        [sys.executable, "-c", _IN_A_DESTRUCTOR],
        stdout=subprocess.PIPE,
        text=True,
        timeout=STOP_LIMIT_S,
    )
    assert ended.stdout == "starting\nexit hooks ran\n"
    assert ended.returncode == STOPPED


def test_a_stop_during_the_start_runs_the_exit_hooks() -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", _HOOKS], stdout=subprocess.PIPE, text=True
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline() == "starting\n"
        process.terminate()
        output, _ = process.communicate(timeout=STOP_LIMIT_S)
    finally:
        process.kill()
    assert output == "exit hooks ran\n"
    assert process.returncode == STOPPED


class _Host:
    """One arbora process that starts its own engine on a store of its own."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.port, self.engine_port = _free_port(), _free_port()
        config = root / "config"
        config.mkdir()
        (config / "config.json").write_text(
            json.dumps(
                {
                    "ARBORA_AUTH_MODE": "none",
                    "ENABLE_WEB_UI": False,
                    "MESSAGING_INTAKE_ENABLED": False,
                }
            )
        )
        (config / "mcp_config.json").write_text('{"mcpServers": {}}')
        kept = ("PATH", "LANG", "LD_LIBRARY_PATH", "PYTHONPATH")
        self.env = {name: os.environ[name] for name in kept if name in os.environ}
        self.env |= {
            "HOME": str(root),
            "ARBORA_CONFIG_DIR": str(config),
            "ARBORA_AUTH_MODE": "none",
            "ENGINE_LOCAL_PORT": str(self.engine_port),
            "ENGINE_START_TIMEOUT_S": "120",
            "PYTHONUNBUFFERED": "1",
        }

    def start(self, log: Path) -> subprocess.Popen[bytes]:
        command = [sys.executable, "-c", _START, "--transport", "streamable-http"]
        command += ["--host", "127.0.0.1", "--port", str(self.port)]
        with log.open("wb") as stream:
            return subprocess.Popen(
                [*command, "--auth-type", "none"],
                env=self.env,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )

    def reached(self, phase: str, log: Path) -> bool:
        if phase == ENGINE_SPAWNED:
            return self.engines() != []
        return phase in log.read_text(errors="replace")

    def answers(self) -> bool:
        try:
            url = f"http://127.0.0.1:{self.port}/health/ready"
            return httpx.get(url, timeout=10).status_code == 200
        except httpx.TransportError:
            return False

    def engines(self) -> list[int]:
        """The running engines on this host's port."""
        found = []
        for entry in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                words = entry.read_bytes().split(b"\0")
            except OSError:
                continue
            if f"127.0.0.1:{self.engine_port}".encode() in words:
                found.append(int(entry.parent.name))
        return found


def _until(process: subprocess.Popen[bytes], log: Path, reached, what: str) -> None:
    deadline = time.monotonic() + START_LIMIT_S
    while not reached():
        text = log.read_text(errors="replace")
        assert process.poll() is None, f"arbora ended before {what}\n{text[-4000:]}"
        assert time.monotonic() < deadline, f"no {what}\n{text[-4000:]}"
        time.sleep(0.05)


def _stopped(process: subprocess.Popen[bytes], log: Path) -> float:
    """Send the stop signal and return how long arbora took to end by itself."""
    began = time.monotonic()
    process.send_signal(signal.SIGTERM)
    try:
        code = process.wait(timeout=STOP_LIMIT_S)
    except subprocess.TimeoutExpired:
        pytest.fail(f"arbora did not end\n{log.read_text(errors='replace')[-6000:]}")
    assert code == STOPPED, log.read_text(errors="replace")[-6000:]
    return time.monotonic() - began


def _stop_in_order(
    host: _Host, process: subprocess.Popen[bytes], log: Path, what: str
) -> None:
    """Arbora ends first; its engine closes the store and ends by itself."""
    took = _stopped(process, log)
    deadline = time.monotonic() + ENGINE_LIMIT_S - took
    while host.engines():
        assert time.monotonic() < deadline, f"{what}: the engine did not end"
        time.sleep(0.2)
    closed = ENGINE_LIMIT_S - (deadline - time.monotonic())
    print(f"{what}: arbora ended after {took:.1f} s, its engine after {closed:.1f} s")


@pytest.mark.real_boot
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
@pytest.mark.parametrize("phase", PHASES)
def test_a_stop_during_the_start_of_a_real_host_leaves_no_engine(
    phase: str, tmp_path: Path
) -> None:
    host = _Host(tmp_path)
    log = tmp_path / "first.log"
    process = host.start(log)
    try:
        _until(process, log, lambda: host.reached(phase, log), what=phase)
        _stop_in_order(host, process, log, phase)

        # The same store serves the next start, and that one stops in order too.
        log = tmp_path / "second.log"
        process = host.start(log)
        _until(process, log, host.answers, what="ready answer")
        _stop_in_order(host, process, log, "second start")
    finally:
        process.kill()
        process.wait()
        for pid in host.engines():
            os.kill(pid, signal.SIGKILL)
