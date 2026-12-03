"""The offline ``arbora-inventory`` command (ARBORA-OPS-R959.8)."""

from __future__ import annotations

import socket
from pathlib import Path

import medulla.engine as machine
import pytest

from arbora.inventory.build import build_records
from arbora.inventory.cli import main
from arbora.inventory.records import canonical_text
from tests.inventory._world import HOSTS_YAML, TENANT, bundle

DIGEST = str(machine.machine_hosts_digest(HOSTS_YAML))


def _files(tmp_path: Path) -> tuple[Path, Path]:
    hosts = tmp_path / "hosts.yml"
    hosts.write_text(HOSTS_YAML, encoding="utf-8")
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(canonical_text(bundle(DIGEST).dump()), encoding="utf-8")
    return hosts, snapshot


@pytest.mark.spec("ARBORA-OPS-R959.8")
def test_replay_build_runs_with_sockets_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts, snapshot = _files(tmp_path)

    def no_socket(*args: object, **kwargs: object) -> None:
        raise AssertionError("the replay build opened a socket")

    monkeypatch.setattr(socket, "socket", no_socket)
    out = tmp_path / "records.json"
    code = main(
        [
            "build",
            "--hosts",
            str(hosts),
            "--tenant",
            TENANT,
            "--replay",
            str(snapshot),
            "--records-out",
            str(out),
        ]
    )
    assert code == 0 and out.read_text(encoding="utf-8")
    again = main(["describe", "--records", str(out), "--machine", "alpha"])
    assert again == 0


@pytest.mark.spec("ARBORA-OPS-R959.8")
def test_live_build_without_replay_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hosts, _ = _files(tmp_path)
    assert main(["build", "--hosts", str(hosts), "--tenant", TENANT]) == 2
    assert "live collection needs the served operation" in capsys.readouterr().err
    assert main(["build"]) == 2  # bad usage


@pytest.mark.spec("ARBORA-OPS-R959.8")
def test_cli_and_served_build_produce_identical_records(tmp_path: Path) -> None:
    hosts, snapshot = _files(tmp_path)
    out = tmp_path / "records.json"
    assert (
        main(
            [
                "build",
                "--hosts",
                str(hosts),
                "--tenant",
                TENANT,
                "--replay",
                str(snapshot),
                "--records-out",
                str(out),
            ]
        )
        == 0
    )
    served = build_records(TENANT, HOSTS_YAML, bundle(DIGEST)).canonical_json()
    assert out.read_text(encoding="utf-8") == served
