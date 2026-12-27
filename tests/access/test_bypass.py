"""The file that switches the bypass, as arbora and the host read it (ARBORA-OPS-R918.29)."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arbora.access.bypass import (
    BYPASS_FILE,
    MAX_MS,
    Allowance,
    read_bypass,
    remove_bypass,
    write_bypass,
)
from arbora.identity.cli import main

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

NOW = 1_800_000_000_000
HOUR = 3_600_000
ON = Allowance("tenant:one", ("person:ed",), ("editor",), HOUR, NOW, NOW + HOUR)
ME = os.getuid()


def _seal(folder: Path) -> Path:
    """What arbora sees: neither the folder nor the file is its own to write."""
    (folder / BYPASS_FILE).chmod(0o444)
    folder.chmod(0o555)
    return folder


@pytest.fixture
def folder(tmp_path: Path) -> Any:
    place = tmp_path / "bypass"
    write_bypass(place, ON)
    yield place
    place.chmod(0o755)


def test_the_file_of_the_host_allows_the_mode_until_its_end(folder: Path) -> None:
    _seal(folder)
    assert read_bypass(folder, NOW, owner=ME) == ON
    assert read_bypass(folder, NOW - 1, owner=ME) is None
    assert read_bypass(folder, ON.until_ms, owner=ME) is None


def test_no_file_no_folder_and_another_owner_are_off(folder: Path) -> None:
    _seal(folder)
    assert read_bypass(folder, NOW, owner=ME + 1) is None
    assert read_bypass(folder / "absent", NOW, owner=ME) is None
    folder.chmod(0o755)
    assert remove_bypass(folder) is True and remove_bypass(folder) is False
    assert read_bypass(folder, NOW, owner=ME) is None


@pytest.mark.skipif(ME == 0, reason="root writes everywhere")
def test_what_arbora_could_write_itself_is_off(folder: Path) -> None:
    assert read_bypass(folder, NOW, owner=ME) is None
    folder.chmod(0o555)
    assert read_bypass(folder, NOW, owner=ME) is None


def _shared_file(folder: Path) -> None:
    (folder / BYPASS_FILE).chmod(0o464)


def _linked_file(folder: Path) -> None:
    (folder / BYPASS_FILE).rename(folder / "real")
    (folder / BYPASS_FILE).symlink_to("real")


def _piped_file(folder: Path) -> None:
    (folder / BYPASS_FILE).unlink()
    os.mkfifo(folder / BYPASS_FILE, 0o444)


@pytest.mark.parametrize("change", [_shared_file, _linked_file, _piped_file])
def test_a_file_that_is_not_roots_plain_file_is_off(
    folder: Path, change: Callable[[Path], None]
) -> None:
    change(folder)
    folder.chmod(0o555)
    assert read_bypass(folder, NOW, owner=ME, by_the_host=True) is None


def _row(**changes: Any) -> dict[str, Any]:
    row = {"tenant": ON.tenant, "people": ["person:ed"], "clients": ["editor"]}
    times = {"longest_ms": HOUR, "since_ms": NOW, "until_ms": ON.until_ms}
    return row | times | changes


@pytest.mark.parametrize(
    "content",
    [
        "",
        "[]",
        "{",
        json.dumps(_row(people=[""])),
        json.dumps(_row(people=[])),
        json.dumps(_row(people=None)),
        json.dumps(_row(people="person:ed")),
        json.dumps(_row(longest_ms=0)),
        json.dumps(_row(longest_ms=MAX_MS + 1)),
        # The file of an earlier arbora named one person and switched the mode on.
        json.dumps(
            {k: v for k, v in _row(person="person:ed").items() if k != "people"}
        ),
        json.dumps(_row(tenant=" ")),
        json.dumps(_row(clients=[])),
        json.dumps(_row(clients="editor")),
        json.dumps(_row(clients=[""])),
        json.dumps(_row(until_ms=NOW + MAX_MS + 1)),
        json.dumps(_row(until_ms=NOW)),
        json.dumps(_row(since_ms=True)),
        json.dumps(_row(until_ms=float(ON.until_ms))),
        json.dumps(_row(more=1)),
    ],
)
def test_any_other_content_is_off(folder: Path, content: str) -> None:
    (folder / BYPASS_FILE).write_text(content)
    assert read_bypass(folder, NOW, owner=ME, by_the_host=True) is None


def _host(folder: Path, *words: str, **ports: Any) -> int:
    from arbora.identity.bypass_cli import bypass_command

    stated: dict[str, Any] = {"owner": ME, "now_ms": lambda: NOW}
    stated |= {"sudo": lambda _user: False} | ports
    return bypass_command(words, folder=folder, **stated)


FOR_ED = (
    "allow",
    "--tenant",
    "tenant:one",
    "--person",
    "person:ed",
    "--client",
    "editor",
)


def test_the_host_allows_reads_and_forbids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "new" / "bypass"
    assert _host(folder, *FOR_ED) == 0
    out = capsys.readouterr()
    assert "can then lead to a critical action\nwithout a stop" in out.err
    assert json.loads(out.out)["detail"]["people"] == ["person:ed"]
    found = read_bypass(folder, NOW, owner=ME, by_the_host=True)
    assert found is not None
    assert (found.longest_ms, found.until_ms - NOW) == (8 * HOUR, MAX_MS)
    assert _host(folder, "status") == 0
    assert json.loads(capsys.readouterr().out)["detail"]["allowed"] is True
    assert _host(folder, "forbid") == 0 and _host(folder, "forbid") == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["detail"] == {
        "allowed": False
    }


@pytest.mark.parametrize("span", ["31d", "721h", "0h", "8", "-1h", "forever"])
@pytest.mark.parametrize("time", ["--for", "--longest"])
def test_the_host_refuses_a_time_beyond_thirty_days(
    tmp_path: Path, span: str, time: str
) -> None:
    assert _host(tmp_path / "bypass", *FOR_ED, f"{time}={span}") == 2
    assert not (tmp_path / "bypass").exists()


@pytest.mark.parametrize("words", [FOR_ED, ("forbid",)])
def test_only_root_of_the_host_changes_the_switch(
    folder: Path, words: tuple[str, ...]
) -> None:
    before = (folder / BYPASS_FILE).read_bytes()
    assert _host(folder, *words, owner=ME + 1) == 2
    assert (folder / BYPASS_FILE).read_bytes() == before


@pytest.mark.parametrize("free", [True, False])
def test_a_sudo_without_password_is_named_and_does_not_stop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    free: bool,
) -> None:
    monkeypatch.setenv("SUDO_USER", "ed")
    assert _host(tmp_path / "bypass", *FOR_ED, sudo=lambda user: free) == 0
    assert ("sudo asks ed for no password" in capsys.readouterr().err) is free


def test_the_command_needs_neither_engine_nor_identity_provider(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The environment of the other commands is not even opened."""

    def unreachable() -> Any:
        raise AssertionError("the switch opened the engine environment")

    assert main(["bypass", "status"], environment=unreachable) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    monkeypatch.setattr("os.geteuid", lambda: 12345)
    assert main(["bypass", "off"], environment=unreachable) == 2
