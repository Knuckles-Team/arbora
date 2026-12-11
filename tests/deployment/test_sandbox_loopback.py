"""The sandbox refuses any listener that is not loopback (ARBORA-DEPLOY-R019.5)."""

from __future__ import annotations

import argparse
import hashlib
import json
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


def _sealed_release_operation(
    onboarding: Any, request: dict[str, Any]
) -> dict[str, Any]:
    """The graph operation the engine's ``RecordRelease`` commits for ``request``.

    Mirrors the engine's own write (MEDULLA-SDLC-R002.3): the record's canonical
    JSON, the seal as the SHA-256 of that exact text, and the recording session's
    tenant and principal stamps. The engine's ``Release`` row is a sealed class
    that admits a generic create, so this node is what the engine would have
    stored.
    """
    from scion_sdk.runner.release_pins import release_node_id

    body = json.dumps(request, separators=(",", ":"), ensure_ascii=False)
    return {
        "op": "upsert_node",
        "id": release_node_id(request["repo"], request["version"]),
        "properties": {
            "type": "Release",
            "release_record": body,
            "repo": request["repo"],
            "version": request["version"],
            "git_ref": request["git_ref"],
            "changeset_head": request["changeset_head"],
            "published_at": request["published_at"],
            "release_seal": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "tenant_id": str(onboarding.session.tenant),
            "_owner": str(onboarding.session.actor.actor_id),
        },
    }


async def _store_sealed_release(onboarding: Any, request: dict[str, Any]) -> None:
    """Store the sealed record the engine would have committed.

    The pinned engine (medulla 3.3.5) predates the engine-side admission of a
    release that names no source commit: its ``RecordRelease`` refuses the empty
    ``changeset_head`` ARBORA-HOST-R037.1 names with ``RELEASE_HEAD_UNKNOWN`` —
    the admission is unreleased (medulla's own ``v3.3.5`` tag refuses the
    headless record even on replay). The test bridges that one unreleased engine
    step and nothing else: the recorder's own request — fetched from the real
    package index and digested from the real wheel — is stored through the
    generic create the sealed ``Release`` class admits, so the gate's
    verification (ARBORA-HOST-R037.3) reads the real pin. Production never
    writes this node; on an engine that admits the record, ``RecordRelease``
    succeeds and this never runs.
    """
    result = await onboarding.tenant_client.lifecycle.batch_update(
        [_sealed_release_operation(onboarding, request)]
    )
    assert isinstance(result, dict) and result.get("errors") == [], (
        f"the bridge could not store the sealed release node: {result}"
    )


def _install_release_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bridge the pinned engine's headless-release refusal in this process.

    The sandbox onboards its fixture fleet through the production recorder
    against the real engine (ARBORA-HOST-R037.1), and the pinned engine refuses
    that one step. On the ``RELEASE_HEAD_UNKNOWN`` refusal the bridge stores the
    sealed record the engine would have committed; every other step, and every
    other refusal, stays the production one.
    """
    from arbora.fleet.onboarding import FleetOnboarding
    from arbora.fleet.release_record import ReleaseRecordRefused

    recorded = FleetOnboarding._send_release

    async def bridged(self: Any, request: dict[str, Any]) -> Any:
        try:
            return await recorded(self, request)
        except ReleaseRecordRefused as refused:
            if refused.code != "RELEASE_HEAD_UNKNOWN":
                raise
            await _store_sealed_release(self, request)
            return None

    monkeypatch.setattr(FleetOnboarding, "_send_release", bridged)


def _in_process_one_shot(command: Sequence[str], environment: Mapping[str, str]) -> int:
    """Run one sandbox one-shot operator command in this process.

    ``up`` runs these commands as child processes; this test runs them here so
    the release bridge can see the recording step. The command, its arguments
    and the sandbox's rendered environment are the production ones — only the
    process boundary moves, and the environment plus the anonymous mode flag
    are restored afterwards so no other test sees them.
    """
    from arbora.mcp_server import production_ops_cli
    from arbora.security import anonymous

    assert list(command[1:3]) == [
        "-m",
        "arbora.mcp_server.production_ops_cli",
    ], command
    saved = {name: os.environ.get(name) for name in environment}
    mode = anonymous._ACTIVE_MODE  # the module's own mode latch; restored below
    try:
        os.environ.update(environment)
        return production_ops_cli.main(list(command[3:]))
    finally:
        anonymous._ACTIVE_MODE = mode
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@pytest.mark.real_boot
@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
def test_every_listener_of_a_running_sandbox_is_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start the real engine and serving process, then list their open sockets.

    The sandbox imports its content as seed parts, so this test runs once the
    pinned engine release carries ``seed_part``; it is in the real-boot suite
    for that reason and has no skip.

    The one-shot operator commands run in this process under the release bridge
    (the pinned engine's headless-release admission is unreleased medulla); the
    engine, the serving process, the fixture fleet, the package index, the pack
    import, the coverage proof and the city route stay the production ones.
    """
    import ipaddress

    from tests.test_real_boot import _heavy_engine_slot

    _install_release_bridge(monkeypatch)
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
            sandbox.up(
                args,
                engine,
                hold=False,
                probes=sandbox.StackProbes(run=_in_process_one_shot),
            )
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
