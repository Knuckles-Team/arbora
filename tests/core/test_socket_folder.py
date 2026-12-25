"""A socket finds a place however long the temporary folder is (ARBORA-PTE-R007.1)."""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path
from typing import Any

import pytest

from arbora.core.socket_folder import socket_folder
from arbora.execution.run_door import RunDoor

pytestmark = pytest.mark.spec("ARBORA-PTE-R007.1")


@pytest.fixture
def long_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / ("long-name-" * 12)
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def test_a_short_folder_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    with tempfile.TemporaryDirectory(dir="/tmp") as short:
        monkeypatch.setattr(tempfile, "tempdir", short)
        assert socket_folder("arbora-", "a.sock").parent == Path(short)


def test_a_socket_opens_below_a_long_folder(long_folder: Path) -> None:
    folder = socket_folder("arbora-", "a.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as opened:
            opened.bind(str(folder / "a.sock"))
        assert folder.stat().st_mode & 0o777 == 0o700
        assert list(long_folder.iterdir()) == []
    finally:
        (folder / "a.sock").unlink(missing_ok=True)
        folder.rmdir()


async def test_the_door_of_a_program_opens_below_a_long_folder(
    long_folder: Path,
) -> None:
    async def gate(_tool: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        return {}

    door = RunDoor(gate, finder=None, wall_time_ms=1000, launch_ms=1000, max_calls=1)
    async with door:
        place = door.socket_path
        assert place.is_socket()
    assert not place.parent.exists() and long_folder.exists()
