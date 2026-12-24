"""What counts as a backup and as a restore (ARBORA-DEPLOY-R615)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import engine_backup, production_ops

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R615")

MANIFEST: dict[str, Any] = {
    "format_version": 77,
    "engine_version": "9.9.9",
    "shard_count": 3,
    "bundled_stores": {"rbac.redb": 4},
    "excluded_stores": {"jobs.redb": "queued work"},
}


def _bundle(root: Path, name: str = "bundle-1", **changes: Any) -> Path:
    bundle = root / name
    bundle.mkdir()
    (bundle / "MANIFEST.json").write_text(json.dumps({**MANIFEST, **changes}))
    return bundle


class _Client:
    """An engine client whose backup answers, refuses or runs out of time."""

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.asked: list[Any] = []
        self.admin = SimpleNamespace(backup=self._backup)

    async def _backup(self, destination: str, label: str) -> Any:
        self.asked.append(destination)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _engine_error(code: str) -> Exception:
    from medulla import EngineResponseError

    return EngineResponseError(code, "detail")


async def test_the_engine_gets_a_name_and_its_receipt_is_returned(
    tmp_path: Path,
) -> None:
    client = _Client({"shards": 3})
    receipt = await engine_backup.request_backup(
        client, tmp_path / "bundle-1", limit_s=0
    )
    assert client.asked == ["bundle-1"]
    assert receipt == {"shards": 3}


@pytest.mark.parametrize(
    "late", [_engine_error("TIMEOUT"), TimeoutError()], ids=["engine", "client"]
)
async def test_a_time_out_waits_for_the_finished_bundle(
    tmp_path: Path, late: Exception
) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            _bundle(tmp_path)

    receipt = await engine_backup.request_backup(
        _Client(late), tmp_path / "bundle-1", limit_s=60, sleep=sleep
    )
    assert receipt is None and len(waits) == 3


async def test_a_time_out_without_a_bundle_ends_at_the_limit(tmp_path: Path) -> None:
    async def sleep(_seconds: float) -> None:
        return None

    with pytest.raises(engine_backup.EngineBackupError) as refused:
        await engine_backup.request_backup(
            _Client(TimeoutError()), tmp_path / "bundle-1", limit_s=20, sleep=sleep
        )
    assert refused.value.code == "BACKUP_INCOMPLETE"


async def test_another_refusal_is_not_waited_for(tmp_path: Path) -> None:
    with pytest.raises(Exception, match="INVALID_ARGUMENT"):
        await engine_backup.request_backup(
            _Client(_engine_error("INVALID_ARGUMENT")), tmp_path / "b", limit_s=60
        )


def test_the_report_names_every_store_the_bundle_lacks() -> None:
    receipt = {"excluded_stores": {"blob.redb": "too large"}}
    report = engine_backup.bundle_report(MANIFEST, "9.9.9", receipt)
    # Any format number passes: the engine that is served wrote it.
    assert report["format_version"] == 77
    assert report["bundled_stores"] == ["rbac.redb"]
    assert report["stores_not_in_bundle"] == ["blob.redb", "jobs.redb"]


def test_a_bundle_of_another_engine_does_not_count() -> None:
    with pytest.raises(engine_backup.EngineBackupError) as refused:
        engine_backup.bundle_report(MANIFEST, "10.0.0", None)
    assert refused.value.code == "BACKUP_FOREIGN"


def test_a_backup_does_not_begin_without_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    newest = _bundle(tmp_path)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(10, 9, 1))
    with pytest.raises(engine_backup.EngineBackupError) as refused:
        engine_backup.require_space(tmp_path, newest)
    assert refused.value.code == "BACKUP_NO_SPACE"
    engine_backup.require_space(tmp_path, None)


@pytest.fixture
def _command(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """``_backup`` over a client that writes ``bundles`` as the engine would."""
    import medulla

    served: dict[str, Any] = {"version": "9.9.9", "root": None}

    class Client(_Client):
        async def health(self) -> dict[str, Any]:
            return {"version": served["version"]}

        async def close(self) -> None:
            return None

    class Connect:
        @staticmethod
        async def connect(**_transport: Any) -> Any:
            client = Client({})
            answer = client.admin.backup

            async def backup(destination: str, label: str) -> Any:
                _bundle(served["root"], destination)
                return await answer(destination, label)

            client.admin.backup = backup
            return client

    monkeypatch.setattr(medulla, "MedullaClient", Connect)
    monkeypatch.setattr(production_ops, "_coordinator_transport", dict)
    monkeypatch.setattr(production_ops, "_verified_context", dict)
    monkeypatch.setattr(production_ops, "_required_env", lambda _name: "x")
    monkeypatch.setenv("ARBORA_BACKUP_RETENTION_COUNT", "2")
    return served


async def test_a_bundle_that_fails_the_check_is_kept_and_nothing_is_pruned(
    tmp_path: Path, _command: dict[str, Any]
) -> None:
    _command.update(root=tmp_path, version="10.0.0")
    for number in range(3):
        _bundle(tmp_path, f"bundle-old-{number}")
    with pytest.raises(engine_backup.EngineBackupError):
        await production_ops._backup(tmp_path)
    assert len(list(tmp_path.glob("bundle-*/MANIFEST.json"))) == 4


async def test_a_counted_bundle_prunes_the_older_ones(
    tmp_path: Path, _command: dict[str, Any]
) -> None:
    _command.update(root=tmp_path)
    for number in range(3):
        _bundle(tmp_path, f"bundle-old-{number}")
    report = await production_ops._backup(tmp_path)
    assert report["ok"] and report["pruned_bundle_count"] == 2
    assert (tmp_path / report["bundle"]).is_dir()


def _tool(monkeypatch: pytest.MonkeyPatch, **result: Any) -> list[list[str]]:
    ran: list[list[str]] = []

    def run(command: list[str], **_options: Any) -> Any:
        ran.append(command)
        return SimpleNamespace(**{"stdout": "", "stderr": "", **result})

    monkeypatch.setattr(subprocess, "run", run)
    return ran


def test_a_restore_names_the_shards_and_returns_the_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = _tool(
        monkeypatch,
        returncode=0,
        stdout="restore OK: K=3 -> 3 shards | graphs=2 nodes=7 edges=5 ledger=1\n",
    )
    counts = engine_backup.restore_bundle("engine", _bundle(tmp_path), tmp_path / "out")
    assert ran[0][:2] == ["engine", "restore"] and ran[0][-2:] == ["--shards", "3"]
    assert counts == {"graphs": 2, "nodes": 7, "edges": 5, "ledger": 1}


def test_a_refused_restore_carries_the_reason_of_the_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tool(monkeypatch, returncode=1, stderr="restore FAILED: bundle format version 9\n")
    with pytest.raises(engine_backup.EngineBackupError) as refused:
        engine_backup.restore_bundle("engine", _bundle(tmp_path), tmp_path / "out")
    assert refused.value.code == "RESTORE_REFUSED"
    assert "bundle format version 9" in str(refused.value)


def test_the_trial_engine_shares_no_door_and_no_state_with_the_served_one(
    tmp_path: Path,
) -> None:
    """Only the keys and the rules of the served engine go to the engine of the trial."""
    seen, program = tmp_path / "seen.json", tmp_path / "engine"
    program.write_text(
        f"#!{sys.executable}\n"
        "import json, os, socket, sys, time\n"
        "door = sys.argv[sys.argv.index('--socket-path') + 1]\n"
        "held = socket.socket(socket.AF_UNIX); held.bind(door); held.listen()\n"
        f"json.dump([sys.argv[1:], dict(os.environ)], open({str(seen)!r}, 'w'))\n"
        "time.sleep(60)\n"
    )
    program.chmod(0o700)
    served = {
        "GRAPH_SERVICE_AUTH_SECRET": "held",
        "GRAPH_SERVICE_TCP_ADDR": "0.0.0.0:9100",
        "GRAPH_SERVICE_SOCKET": "/srv/live.sock",
        "GRAPH_SERVICE_PERSIST_DIR": "/srv/live",
        "MEDULLA_OBS_ADDR": "0.0.0.0:9464",
        "MEDULLA_RAFT_BIND_ADDR": "0.0.0.0:9300",
        "MEDULLA_SECURITY_STATE_DIR": "/srv/state",
    }
    with engine_backup.scratch_engine(
        str(program), tmp_path / "store", served, limit_s=30
    ) as door:
        assert door.is_socket()
        private = door.parent
        _wait_for(seen)
    arguments, settings = json.loads(seen.read_text())
    assert arguments == [
        "--socket-path",
        str(door),
        "--persist-dir",
        str(tmp_path / "store"),
    ]
    assert settings["GRAPH_SERVICE_AUTH_SECRET"] == "held"
    assert settings["MEDULLA_SECURITY_STATE_DIR"] == str(private / "security")
    assert not {name for name in served if name.endswith("_ADDR")} & settings.keys()
    assert "GRAPH_SERVICE_SOCKET" not in settings
    assert "GRAPH_SERVICE_PERSIST_DIR" not in settings
    assert not private.exists()


def _wait_for(written: Path) -> None:
    deadline = time.monotonic() + 30
    while not (written.exists() and written.read_text().endswith("]")):
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_a_trial_engine_that_stops_says_why_without_a_place(tmp_path: Path) -> None:
    program = tmp_path / "engine"
    program.write_text("#!/bin/sh\necho 'Error: no key for /srv/live/store.redb'\n")
    program.chmod(0o700)
    with pytest.raises(engine_backup.EngineBackupError) as stopped:
        with engine_backup.scratch_engine(
            str(program), tmp_path / "store", {}, limit_s=30
        ):
            raise AssertionError("the engine never opened")
    assert stopped.value.code == "RESTORE_NOT_SERVED"
    assert "Error: no key for <path>" in str(stopped.value)
