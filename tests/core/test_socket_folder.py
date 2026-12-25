"""A socket finds a place however long the temporary folder is (ARBORA-PTE-R007.1)."""

from __future__ import annotations

import socket
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.api.errors import ArboraErrorCode, _public_details
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import composed_execution
from arbora.core.socket_folder import SocketFolderTooLong, socket_folder
from arbora.deployment.engine_backup import EngineBackupError, scratch_engine
from arbora.execution.run_door import RunDoor

pytestmark = pytest.mark.spec("ARBORA-PTE-R007.1")


@pytest.fixture
def short_folder() -> Iterator[str]:
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        yield folder


@pytest.fixture
def long_folder(
    tmp_path: Path, short_folder: str, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """The temporary folder is long, and the user's own runtime folder is short."""
    folder = tmp_path / ("long-name-" * 12)
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    monkeypatch.setenv("XDG_RUNTIME_DIR", short_folder)
    return folder


def _door() -> RunDoor:
    async def gate(_tool: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        return {}

    return RunDoor(gate, finder=None, wall_time_ms=1000, launch_ms=1000, max_calls=1)


def test_a_short_folder_is_used(
    short_folder: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", short_folder)
    assert socket_folder("arbora-", "a.sock").parent == Path(short_folder)


def test_a_socket_opens_beside_a_long_folder(
    long_folder: Path, short_folder: str
) -> None:
    folder = socket_folder("arbora-", "a.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as opened:
        opened.bind(str(folder / "a.sock"))
    assert folder.parent == Path(short_folder)
    assert folder.stat().st_mode & 0o777 == 0o700
    assert list(long_folder.iterdir()) == []


async def test_the_door_of_a_program_opens_beside_a_long_folder(
    long_folder: Path,
) -> None:
    door = _door()
    async with door:
        place = door.socket_path
        assert place.is_socket()
    assert not place.parent.exists() and long_folder.exists()


@pytest.mark.parametrize("runtime", ["", "long", "missing"])
async def test_without_a_short_folder_the_refusal_names_folder_and_setting(
    long_folder: Path,
    runtime: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    places = {"": "", "long": str(long_folder), "missing": "/no/such/folder"}
    monkeypatch.setenv("XDG_RUNTIME_DIR", places[runtime])
    with pytest.raises(SocketFolderTooLong) as refused:
        socket_folder("arbora-", "a.sock")
    assert str(long_folder) in str(refused.value) and "TMPDIR" in str(refused.value)
    with pytest.raises(OperationRefused) as told:
        await composed_execution._opened(_door())
    assert str(long_folder) in caplog.text
    shown = _public_details(ArboraErrorCode.UNAVAILABLE, told.value.details)
    assert "TMPDIR" in shown["next_step"] and "too_long" in shown["reason"]
    limits = {"limit_s": 1.0}
    with (
        pytest.raises(EngineBackupError, match="TMPDIR"),
        scratch_engine("engine", long_folder, {}, **limits),
    ):
        pass
