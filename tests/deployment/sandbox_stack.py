"""Drive the real ``arbora-sandbox`` stack from a test (L5, linux only)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from arbora.deployment import sandbox

#: Boot of the engine plus the serving process; the engine log shows ~30 s on a warm host.
BOOT_TIMEOUT_S = 240

#: Why the served stack cannot boot yet: the serving process stops at startup.
A2A_SKIP = (
    "the served process stops at startup on scion-sdk 0.13.2 "
    "('storage must implement list_contexts'); it starts once the A2A storage "
    "rows ARBORA-A2A-R001.3 and ARBORA-A2A-R001.3.1 land"
)
#: Why the fixture fleet cannot start yet: the pinned SDK predates it.
FIXTURE_FLEET_SKIP = (
    "needs scion-sdk release with SCION-CONNECTOR-CONTROL-R932 "
    "(the pinned scion-sdk has no scion_sdk.fixtures)"
)
#: Why no bundled scenario exists yet: the published city package predates them.
SCENARIOS_SKIP = "needs arbora-city release with CITY-SOURCE-R011.3 (bundled scenarios)"
#: The city route's page shell, as the web UI co-service answers it (R019.7).
CITY_PAGE = '<!doctype html><html><body><div id="root"></div></body></html>'


def city_seams(launcher: sandbox.Launcher) -> sandbox.Seams:
    """``launcher``, and a city route that answers its page shell; no web UI starts."""
    return sandbox.Seams(launcher=launcher, fetch=lambda url, timeout: (200, CITY_PAGE))


def descendants(root_pid: int) -> set[int]:
    """Every live process under ``root_pid`` (read from ``/proc``)."""
    parent: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        parent[int(entry.name)] = int(fields[1])
    found = {root_pid}
    grew = True
    while grew:
        grew = False
        for pid, ppid in parent.items():
            if ppid in found and pid not in found:
                found.add(pid)
                grew = True
    return found


def listeners(pids: set[int]) -> list[tuple[str, int, int]]:
    """``(address, port, pid)`` of each TCP socket in LISTEN state held by ``pids``."""
    inodes: dict[str, int] = {}
    for pid in pids:
        try:
            for fd in Path(f"/proc/{pid}/fd").iterdir():
                target = os.readlink(fd)
                if target.startswith("socket:["):
                    inodes[target[8:-1]] = pid
        except OSError:
            continue
    found: list[tuple[str, int, int]] = []
    for table in ("tcp", "tcp6"):
        lines = Path(f"/proc/net/{table}").read_text().splitlines()[1:]
        for line in lines:
            cols = line.split()
            if cols[3] != "0A" or cols[9] not in inodes:
                continue
            raw, port = cols[1].split(":")
            found.append((_address(raw), int(port, 16), inodes[cols[9]]))
    return found


def _address(raw: str) -> str:
    import ipaddress

    words = [raw[i : i + 8] for i in range(0, len(raw), 8)]
    packed = b"".join(bytes.fromhex(w)[::-1] for w in words)
    return str(ipaddress.ip_address(packed))


def run_command(root: Path, *argv: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "arbora.mcp_server.sandbox_cli",
            "--root",
            str(root),
            *argv,
        ],
        stdout=subprocess.PIPE,
        stderr=(root.parent / f"{argv[0]}.err").open("ab"),
        text=True,
        stdin=subprocess.DEVNULL,
    )


@contextmanager
def booted_sandbox(
    root: Path, webui_port: int, *extra: str
) -> Iterator[tuple[subprocess.Popen[str], dict[str, object]]]:
    """``arbora-sandbox up``, waited until the serving process listens; ``down`` after."""
    holder = run_command(root, "up", "--webui-port", str(webui_port), *extra)
    try:
        assert holder.stdout is not None
        summary = json.loads(holder.stdout.readline())
        serving = int(str(summary["serving"]).rsplit(":", 1)[1])
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while time.monotonic() < deadline:
            if any(
                port == serving for _, port, _ in listeners(descendants(holder.pid))
            ):
                break
            assert holder.poll() is None, "arbora-sandbox up exited before it was ready"
            time.sleep(1)
        else:
            raise AssertionError("the serving process never listened")
        yield holder, summary
    finally:
        if holder.poll() is None:
            holder.send_signal(signal.SIGTERM)
            try:
                holder.wait(timeout=60)
            except subprocess.TimeoutExpired:
                holder.kill()
