"""The engine starts only when absent, and the starter records ownership (ARBORA-DEPLOY-R018.3)."""

from __future__ import annotations

import json
import socket
import stat
import sys
import textwrap
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from arbora.deployment import engine_lock
from arbora.mcp_server import composition
from arbora.mcp_server.composition import (
    EngineRefusal,
    LocalEngineConfig,
    ensure_local_engine,
    stand_down_engine,
)
from arbora.mcp_server.served_engine import EngineAttachments

_FAKE_ENGINE = textwrap.dedent(
    """\
    #!{python}
    import os, signal, socket, sys, time
    if "--help" in sys.argv:
        print("--idle-shutdown-secs <SECS>")
        sys.exit(0)
    with open(os.environ["FAKE_ENGINE_SPAWN_LOG"], "a") as log:
        log.write(" ".join(sys.argv[1:]) + "\\n")
    host, _, port = sys.argv[sys.argv.index("--tcp-addr") + 1].rpartition(":")
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, int(port)))
    server.listen()
    def stop(*_):
        server.close()
        time.sleep(float(os.environ.get("FAKE_ENGINE_STOP_S", "0")))
        os._exit(int(os.environ.get("FAKE_ENGINE_STATUS", "0")))
    signal.signal(signal.SIGTERM, stop)
    while True:
        time.sleep(1)
    """
)


@pytest.fixture
def fake_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    binary = tmp_path / "fake-engine"
    binary.write_text(_FAKE_ENGINE.format(python=sys.executable))
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "spawns.log"
    monkeypatch.setenv("FAKE_ENGINE_SPAWN_LOG", str(log))

    async def healthy(_endpoint: object, _timeout: float) -> dict[str, str]:
        return {"status": "ok", "version": "0.0.0"}

    monkeypatch.setattr(composition, "_engine_health", healthy)
    return str(binary), log


def _config(binary: str, tmp_path: Path, port: int) -> LocalEngineConfig:
    return LocalEngineConfig(
        port=port,
        start_timeout_s=20,
        probe_timeout_s=1,
        stop_grace_s=10,
        binary=binary,
        persist_dir=tmp_path / "store",
    )


@pytest.mark.spec("ARBORA-DEPLOY-R018.3")
def test_absent_starts_once_and_writes_marker_present_starts_nothing(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
) -> None:
    binary, log = fake_engine
    port = free_port()
    config = _config(binary, tmp_path, port)

    endpoint = ensure_local_engine(config, attachments)
    assert endpoint.address == f"127.0.0.1:{port}"
    assert attachments.spawned == 1
    spawns = log.read_text().splitlines()
    assert len(spawns) == 1
    assert f"--tcp-addr 127.0.0.1:{port}" in spawns[0]
    assert "--idle-shutdown-secs 300" in spawns[0]
    marker = engine_lock.engine_marker_path(endpoint.address)
    pid = json.loads(marker.read_text())["pid"]
    assert pid == attachments.attached[endpoint.address].process.pid

    # A second call in the same process attaches to the same engine and starts nothing.
    assert ensure_local_engine(config, attachments) == endpoint
    assert len(log.read_text().splitlines()) == 1

    # Standing down stops the engine this host started and removes the marker.
    assert stand_down_engine(endpoint, attachments) is True
    assert not marker.exists()

    # A running engine that this process did not start: nothing is started, no marker.
    port2 = free_port()
    import subprocess

    peer = subprocess.Popen(  # noqa: S603 - the fake engine, a fixed argv
        [binary, "--tcp-addr", f"127.0.0.1:{port2}"]
    )
    try:
        config2 = _config(binary, tmp_path, port2)
        import time

        deadline = time.monotonic() + 20
        while composition.probe_engine(config2.endpoint, 1).state != "running":
            assert time.monotonic() < deadline
            time.sleep(0.2)
        before = len(log.read_text().splitlines())
        attached = ensure_local_engine(config2, attachments)
        assert len(log.read_text().splitlines()) == before
        assert not engine_lock.engine_marker_path(attached.address).exists()
        assert stand_down_engine(attached, attachments) is False
    finally:
        peer.terminate()
        peer.wait()


@pytest.mark.spec("ARBORA-DEPLOY-R018.4")
def test_an_engine_with_the_store_of_another_installation_is_refused(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
) -> None:
    config = _config(fake_engine[0], tmp_path, free_port())
    endpoint = ensure_local_engine(config, attachments)
    second = EngineAttachments()
    with pytest.raises(EngineRefusal) as refused:
        ensure_local_engine(replace(config, persist_dir=tmp_path / "other"), second)
    assert refused.value.code == "ENGINE_STORE_DIFFERS"
    assert "ENGINE_LOCAL_PORT" in refused.value.detail
    assert not second.attached
    assert not (tmp_path / "other").exists()

    # The same store, and a marker of a release that did not write the store, attach.
    assert ensure_local_engine(config, second) == endpoint
    assert stand_down_engine(endpoint, second) is False
    marker = engine_lock.engine_marker_path(endpoint.address)
    marked = json.loads(marker.read_text())
    assert str(tmp_path) not in marker.read_text()
    marker.write_text(json.dumps({"pid": marked["pid"]}))
    assert ensure_local_engine(config, second) == endpoint
    assert stand_down_engine(endpoint, second) is False
    assert stand_down_engine(endpoint, attachments) is True


@pytest.mark.spec("ARBORA-DEPLOY-R018.4")
@pytest.mark.parametrize("marker", [None, "not json", '{"pid": 2000000000}'])
def test_without_sign_in_an_engine_that_nothing_proves_is_refused(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
    marker: str | None,
) -> None:
    """The engine of another user of this computer has no marker of this user."""
    config = _config(fake_engine[0], tmp_path, free_port())
    endpoint = ensure_local_engine(config, attachments)
    path = engine_lock.engine_marker_path(endpoint.address)
    own = path.read_text()
    path.unlink()
    if marker is not None:
        path.write_text(marker)
    local = replace(config, extra_args=("--auth-mode", "none"))
    second = EngineAttachments()
    with pytest.raises(EngineRefusal) as refused:
        ensure_local_engine(local, second)
    assert refused.value.code == "ENGINE_STORE_DIFFERS"
    path.write_text(own)
    assert ensure_local_engine(local, second) == endpoint
    assert stand_down_engine(endpoint, second) is False
    assert stand_down_engine(endpoint, attachments) is True


@pytest.mark.spec("ARBORA-DEPLOY-R018.3")
def test_missing_binary_and_old_launch_contract_are_typed_refusals(
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
) -> None:
    config = _config(str(tmp_path / "absent"), tmp_path, free_port())
    with pytest.raises(EngineRefusal) as missing:
        ensure_local_engine(config, attachments)
    assert missing.value.code == "ENGINE_BINARY_MISSING"

    old = tmp_path / "old-engine"
    old.write_text(f"#!{sys.executable}\nprint('--tcp-addr')\n")
    old.chmod(old.stat().st_mode | stat.S_IXUSR)
    with pytest.raises(EngineRefusal) as contract:
        ensure_local_engine(_config(str(old), tmp_path, free_port()), attachments)
    assert contract.value.code == "ENGINE_LAUNCH_CONTRACT_INVALID"


@pytest.mark.spec("ARBORA-DEPLOY-R018.5")
@pytest.mark.parametrize(("status", "reported"), [("0", False), ("3", True)])
def test_an_engine_that_did_not_close_its_store_is_reported(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: str,
    reported: bool,
) -> None:
    monkeypatch.setenv("FAKE_ENGINE_STATUS", status)
    endpoint = ensure_local_engine(
        _config(fake_engine[0], tmp_path, free_port()), attachments
    )
    assert stand_down_engine(endpoint, attachments) is True
    assert not engine_lock.engine_marker_path(endpoint.address).exists()
    assert (f"ended with status {status}" in caplog.text) is reported
    assert (tmp_path / "store.open").exists() is reported


@pytest.mark.spec("ARBORA-DEPLOY-R018.5")
def test_an_engine_that_needs_longer_is_never_killed_and_keeps_its_marker(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("FAKE_ENGINE_STOP_S", "4")
    config = replace(_config(fake_engine[0], tmp_path, free_port()), stop_grace_s=1)
    endpoint = ensure_local_engine(config, attachments)
    process = attachments.attached[endpoint.address].process
    assert process is not None
    assert stand_down_engine(endpoint, attachments) is False
    assert process.poll() is None, "the engine is still closing its store"
    assert engine_lock.engine_marker_path(endpoint.address).exists()
    assert "still closing its store" in caplog.text
    assert process.wait(timeout=20) == 0


@pytest.mark.spec("ARBORA-DEPLOY-R018.5")
def test_the_start_after_a_killed_engine_names_the_open_store(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The host's grace period ends first: the engine is killed while it closes."""
    said = "was not seen to close it cleanly"
    monkeypatch.setenv("FAKE_ENGINE_STOP_S", "30")
    config = replace(_config(fake_engine[0], tmp_path, free_port()), stop_grace_s=1)
    endpoint = ensure_local_engine(config, attachments)
    process = attachments.attached[endpoint.address].process
    assert process is not None
    assert said not in caplog.text, "a new store is not an unclean one"
    assert stand_down_engine(endpoint, attachments) is False
    process.kill()
    process.wait(timeout=10)

    monkeypatch.setenv("FAKE_ENGINE_STOP_S", "0")
    assert ensure_local_engine(config, attachments) == endpoint
    assert said in caplog.text
    # The new engine is owned again, and its clean stop clears the mark.
    assert stand_down_engine(endpoint, attachments) is True
    caplog.clear()
    ensure_local_engine(config, attachments)
    assert said not in caplog.text
    assert stand_down_engine(endpoint, attachments) is True


@pytest.mark.spec("ARBORA-DEPLOY-R018.5")
def test_a_start_waits_for_the_engine_that_still_closes_its_store(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAKE_ENGINE_STOP_S", "6")
    config = replace(_config(fake_engine[0], tmp_path, free_port()), stop_grace_s=1)
    endpoint = ensure_local_engine(config, attachments)
    old = attachments.attached[endpoint.address].process
    assert old is not None
    assert stand_down_engine(endpoint, attachments) is False

    with pytest.raises(EngineRefusal, match="still closing its store") as refused:
        ensure_local_engine(replace(config, start_timeout_s=1), attachments)
    assert refused.value.code == "ENGINE_START_TIMEOUT"
    assert len(fake_engine[1].read_text().splitlines()) == 1

    monkeypatch.setenv("FAKE_ENGINE_STOP_S", "0")
    assert ensure_local_engine(config, attachments) == endpoint
    assert old.wait(timeout=5) == 0
    assert len(fake_engine[1].read_text().splitlines()) == 2
    assert attachments.attached[endpoint.address].process is not old
    assert stand_down_engine(endpoint, attachments) is True


@pytest.mark.spec("ARBORA-DEPLOY-R018.11")
@pytest.mark.parametrize("held_by", ["a server", "an outgoing connection"])
def test_a_taken_port_is_named_with_the_setting_that_solves_it(
    fake_engine: tuple[str, Path],
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    held_by: str,
) -> None:
    with socket.socket() as server, socket.socket() as holder:
        server.bind(("127.0.0.1", 0))
        server.listen()
        holder.bind(("127.0.0.1", 0))
        if held_by == "an outgoing connection":
            holder.connect(server.getsockname())
        port = holder.getsockname()[1]
        with pytest.raises(EngineRefusal, match=str(port)) as refused:
            ensure_local_engine(_config(fake_engine[0], tmp_path, port), attachments)
    assert refused.value.code == "ENGINE_PORT_TAKEN"
    told = composition._with_the_settings_that_help(refused.value)
    assert "ENGINE_LOCAL_PORT" in told.detail and "MEDULLA_BIN" not in told.detail


@pytest.mark.spec("ARBORA-DEPLOY-R018.11")
def test_the_default_port_is_never_given_to_an_outgoing_connection() -> None:
    assert 1024 <= composition.DEFAULT_ENGINE_PORT < 32768


@pytest.mark.spec("ARBORA-DEPLOY-R018.11")
@pytest.mark.parametrize(
    ("said", "quoted"),
    [
        ("error: the store has another format\nError: Custom", "the store has another"),
        ("the last line", 'said "the last line"'),
        ("error: token ghp_" + "a1B2" * 9, "error: token"),
        ("", "with status 3 while starting"),
    ],
    ids=["named", "last line", "secret", "silent"],
)
def test_an_engine_that_ends_early_is_quoted(
    runtime_dir: Path,
    tmp_path: Path,
    attachments: EngineAttachments,
    free_port: Callable[[], int],
    said: str,
    quoted: str,
) -> None:
    binary = tmp_path / "ends"
    lines = ["#!/bin/sh", '[ "$1" = --help ] && echo --idle-shutdown-secs && exit 0']
    lines += ["cat <<'TEXT'", said, "TEXT", "exit 3"]
    binary.write_text("\n".join(lines))
    binary.chmod(0o700)
    config = _config(str(binary), tmp_path, free_port())
    log = engine_lock.engine_log_path(config.endpoint.address)
    log.write_text("error: from an earlier start\n")
    with pytest.raises(EngineRefusal) as refused:
        ensure_local_engine(config, attachments)
    assert quoted in refused.value.detail
    assert "ghp_" not in refused.value.detail
    assert "earlier" not in refused.value.detail
