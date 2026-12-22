"""The sandbox refuses any listener that is not loopback (ARBORA-DEPLOY-R019.5)."""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import sandbox, sandbox_run
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.sandbox_cli import CompositionEngine
from tests.deployment._sandbox_support import healthy_probes
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

LISTENERS = ("engine", "serving", "webui")
WIDE = ["0.0.0.0", "::", "10.0.0.5", "192.168.1.9", "localhost", "example.test", ""]


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
@pytest.mark.parametrize("address", WIDE)
@pytest.mark.parametrize("listener", LISTENERS)
def test_any_non_loopback_bind_refuses_before_a_process_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listener: str,
    address: str,
) -> None:
    started: list[object] = []
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: started.append(config),
    )

    def launcher(command: Sequence[str], environment: Mapping[str, str]) -> int:
        started.append(command)
        return 1

    root = tmp_path / "sandbox"
    args = argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19200,
        serving_port=19201,
        webui_port=19202,
    )
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.up(
            args,
            CompositionEngine(),
            hold=False,
            launcher=launcher,
            listener_hosts={listener: address},
            probes=healthy_probes(),
        )
    assert refused.value.code == "SANDBOX_NOT_LOOPBACK"
    assert listener in str(refused.value)
    assert address in str(refused.value)
    assert started == []
    assert not root.exists()  # no store, state or run file


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_the_plan_accepts_both_loopback_forms_and_names_each_listener() -> None:
    plan = sandbox.bind_plan(
        {
            "engine": ("127.0.0.1", 1),
            "webui": ("::1", 2),
            "fixture-bank": ("127.0.0.1", 3),
        }
    )
    assert plan == {
        "engine": "127.0.0.1:1",
        "webui": "[::1]:2",
        "fixture-bank": "127.0.0.1:3",
    }
    with pytest.raises(SandboxPrincipalRefusal, match="fixture-bank") as refused:
        sandbox.bind_plan({"engine": ("127.0.0.1", 1), "fixture-bank": ("0.0.0.0", 3)})  # noqa: S104
    assert refused.value.code == "SANDBOX_NOT_LOOPBACK"


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_the_sandbox_reads_no_setting_that_widens_a_bind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("ARBORA_HOST", "HOST", "ARBORA_BIND", "WEBUI_HOST"):
        monkeypatch.setenv(name, "0.0.0.0")  # noqa: S104
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address="127.0.0.1:19210"),
    )
    launched: list[Any] = []

    def launch(command: Sequence[str], environment: Mapping[str, str]) -> int:
        launched.append(command)
        return 7

    args = argparse.Namespace(
        root=str(tmp_path),
        principal="operator",
        second_tenant_principal=None,
        port=19210,
        serving_port=19211,
        webui_port=19212,
    )
    summary = sandbox.up(
        args,
        CompositionEngine(),
        hold=False,
        launcher=launch,
        probes=healthy_probes(),
    )
    assert summary["serving"].startswith("127.0.0.1:")
    assert summary["webui"].startswith("127.0.0.1:")
    assert "0.0.0.0" not in " ".join(map(" ".join, launched))  # noqa: S104
    assert (
        sandbox_run.SandboxRun.resume(tmp_path).state
        is sandbox_run.SandboxState.RUNNING
    )


def _descendants(root: int) -> set[int]:
    """``root`` and every process below it, read from ``/proc``."""
    parents: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                stat = (entry / "stat").read_text()
                parents[int(entry.name)] = int(stat.rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
    found = {root}
    grew = True
    while grew:
        grew = False
        for pid, parent in parents.items():
            if parent in found and pid not in found:
                found.add(pid)
                grew = True
    return found


def _socket_inodes(pids: set[int]) -> set[str]:
    inodes: set[str] = set()
    for pid in pids:
        try:
            for fd in Path(f"/proc/{pid}/fd").iterdir():
                target = os.readlink(fd)
                if target.startswith("socket:["):
                    inodes.add(target[8:-1])
        except OSError:
            continue
    return inodes


def _listen_addresses(inodes: set[str]) -> list[str]:
    """The ``address:port`` of every listening TCP socket held by ``inodes``."""
    import ipaddress

    found: list[str] = []
    for table, width in (("tcp", 8), ("tcp6", 32)):
        for line in Path(f"/proc/net/{table}").read_text().splitlines()[1:]:
            fields = line.split()
            if fields[3] != "0A" or fields[9] not in inodes:
                continue
            host, port = fields[1].split(":")
            raw = bytes.fromhex(host)
            words = [raw[i : i + 4][::-1] for i in range(0, len(raw), 4)]
            address = ipaddress.ip_address(b"".join(words))
            found.append(f"{address}:{int(port, 16)}")
    return found


def _browse_without_content(
    url: str, origin: str, body: str | None
) -> tuple[int | None, str]:
    """Load the real scripts and styles; the city's read needs the onboarded fleet."""
    if body is not None:
        return 200, ""
    return sandbox.DEFAULT_PROBES.browse(url, origin, body)


@pytest.mark.real_boot
@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
def test_every_listener_of_a_running_sandbox_is_loopback(tmp_path: Path) -> None:
    """Start the real engine and serving process, then list their open sockets.

    The sandbox imports its content as seed parts, so this test runs once the
    pinned engine release carries ``seed_part``; it is in the real-boot suite
    for that reason and has no skip.

    Only the two one-shot operator commands and the two reads of what they
    provide (the served census and the city's own read) are faked, and only because ARBORA-HOST-R037.1 refuses a connector release whose
    wheel names no source commit: the fixture fleet serves the installed
    scion-sdk wheel's release, no published scion-sdk wheel names one, so a
    real ``onboard-fleet`` refuses every fixture connector and exits nonzero.
    The subject of this test is the bind plan of a running stack — engine,
    fixture fleet, serving process and web UI all run for real and their
    listeners are read from ``/proc`` — and the real record path is proven by
    the boot fixture and the release unit tests. The faked census is built
    from the real manifest's roles, and the coverage proof — the manifest
    check, every connector listening and every connector reporting fixture
    mode — stays real.
    """
    import dataclasses
    import ipaddress

    from tests.test_real_boot import _heavy_engine_slot

    manifest = sandbox.DEFAULT_PROBES.manifest()
    probes = dataclasses.replace(
        sandbox.DEFAULT_PROBES,
        run=lambda command, environment: 0,
        catalog_tools=lambda url: {
            f"fixture-{role['key']}": 1 for role in manifest["roles"]
        },
        browse=_browse_without_content,
    )
    args = argparse.Namespace(
        root=str(tmp_path / "sandbox"),
        principal="operator",
        second_tenant_principal=None,
        port=0,
        serving_port=0,
        webui_port=sandbox._free_port(),
    )
    engine = CompositionEngine()
    with _heavy_engine_slot():
        # A start that fails leaves its run Failed with the fixture fleet
        # already launched; down stops and cleans a Failed run (R019.10), so
        # it runs on every path and no listener outlives the test.
        try:
            sandbox.up(args, engine, hold=False, probes=probes)
            listening = _listen_addresses(_socket_inodes(_descendants(os.getpid())))
        finally:
            sandbox.down(args, engine)
    assert listening, "the running sandbox opened no listener"
    wide = [
        address
        for address in listening
        if not ipaddress.ip_address(address.rsplit(":", 1)[0]).is_loopback
    ]
    assert wide == [], wide
