"""Backup and restore validation against the served engine (ARBORA-DEPLOY-R615).

The engine owns the bundle: its place, its format and what a restore accepts. Arbora
sends a bundle name, waits for the finished bundle and reports what the engine wrote into
the manifest. It holds no format number. A bundle counts when the engine that is served
wrote it; whether it can be restored is decided by the engine's own restore tool.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import shutil
import socket
import subprocess  # nosec B404 -- fixed-argv engine binary
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from arbora.core.socket_folder import SocketFolderTooLong, socket_folder

MANIFEST = "MANIFEST.json"
#: The engine answers so when a backup took longer than one request may take.
_ENGINE_TIMEOUT = "TIMEOUT"
_POLL_S = 5.0
#: The free space a backup needs, as a multiple of the newest complete bundle.
_SPACE_FACTOR = 1.5
_RESTORED = re.compile(r"^restore OK: (?P<counts>.*)$", re.MULTILINE)
_COUNT = re.compile(r"\b(graphs|nodes|edges|ledger|semantic|audit|global)=(\d+)")
_FAILED = re.compile(r"^restore (?:FAILED|REFUSED): (?P<reason>.*)$", re.MULTILINE)


class EngineBackupError(RuntimeError):
    """A backup or a restore that did not end with a usable bundle."""

    def __init__(self, code: str, reason: str) -> None:
        self.code = code
        super().__init__(f"{code}: {reason}")


def bundle_name() -> str:
    """A new logical bundle name; the engine refuses a path."""
    return f"bundle-{int(time.time())}-{secrets.token_hex(6)}"


def read_manifest(bundle: Path) -> dict[str, Any]:
    """The engine's manifest of ``bundle``; the engine writes it last."""
    try:
        value = json.loads((bundle / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EngineBackupError(
            "BACKUP_INCOMPLETE",
            "the archive holds no readable manifest of the bundle; the archive root "
            "must be the backup root of the engine",
        ) from exc
    if not isinstance(value, dict):
        raise EngineBackupError("BACKUP_INCOMPLETE", "the manifest is not an object")
    return value


def require_space(archive_root: Path, newest: Path | None) -> None:
    """Refuse to begin a backup that the archive disk can not hold."""
    if newest is None:
        return
    size = sum(p.stat().st_size for p in newest.rglob("*") if p.is_file())
    free = shutil.disk_usage(archive_root).free
    if free < size * _SPACE_FACTOR:
        raise EngineBackupError(
            "BACKUP_NO_SPACE",
            f"{free} bytes are free and the newest bundle holds {size}",
        )


def _took_too_long(exc: Exception) -> bool:
    return (
        isinstance(exc, TimeoutError) or getattr(exc, "code", None) == _ENGINE_TIMEOUT
    )


async def request_backup(
    client: Any,
    bundle: Path,
    *,
    limit_s: float,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> Mapping[str, Any] | None:
    """Ask for ``bundle`` and return once it is finished: the receipt, if one came.

    A backup longer than one request answers ``TIMEOUT`` while the engine finishes it, so
    a time-out only starts the wait for the manifest.
    """
    try:
        return dict(await client.admin.backup(bundle.name, label="scheduled"))
    except Exception as exc:
        if not _took_too_long(exc):
            raise
    waited = 0.0
    while not (bundle / MANIFEST).is_file():
        if waited >= limit_s:
            raise EngineBackupError(
                "BACKUP_INCOMPLETE",
                f"no manifest {int(limit_s)} seconds after the engine's time-out",
            )
        await sleep(_POLL_S)
        waited += _POLL_S
    return None


def _lacking(
    manifest: Mapping[str, Any], receipt: Mapping[str, Any] | None
) -> set[str]:
    """The stores the engine names as not in the bundle, in the manifest or receipt."""
    named = [manifest.get("excluded_stores"), (receipt or {}).get("excluded_stores")]
    return {str(name) for stores in named for name in stores or ()}


def bundle_report(
    manifest: Mapping[str, Any],
    served_version: str,
    receipt: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """What the bundle holds and lacks; refuses one of another engine version."""
    written_by = str(manifest.get("engine_version") or "")
    if written_by != served_version:
        raise EngineBackupError(
            "BACKUP_FOREIGN",
            f"the bundle is from engine {written_by or 'unknown'}, "
            f"served is {served_version}",
        )
    bundled = manifest.get("bundled_stores")
    if not isinstance(bundled, Mapping) or "excluded_stores" not in manifest:
        raise EngineBackupError(
            "BACKUP_INCOMPLETE", "the manifest does not list its stores"
        )
    return {
        "engine_version": written_by,
        "format_version": manifest.get("format_version"),
        "shards": manifest.get("shard_count"),
        "bundled_stores": sorted(bundled),
        "stores_not_in_bundle": sorted(_lacking(manifest, receipt)),
    }


def restore_bundle(server_bin: str, bundle: Path, destination: Path) -> dict[str, int]:
    """Rebuild ``bundle`` in the empty ``destination``; the engine's tool decides."""
    shards = read_manifest(bundle).get("shard_count")
    if not isinstance(shards, int) or shards < 1:
        raise EngineBackupError("BACKUP_INCOMPLETE", "the manifest names no shards")
    done = subprocess.run(  # nosec B603 -- validated binary and paths
        [
            server_bin,
            "restore",
            "--bundle",
            str(bundle),
            "--persist-dir",
            str(destination),
            "--shards",
            str(shards),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=3600,
    )
    if done.returncode != 0:
        failed = _FAILED.search(f"{done.stdout}\n{done.stderr}")
        raise EngineBackupError(
            "RESTORE_REFUSED",
            failed["reason"] if failed else f"the engine ended with {done.returncode}",
        )
    restored = _RESTORED.search(done.stdout)
    if restored is None:
        raise EngineBackupError("RESTORE_REFUSED", "the engine reported no counts")
    return {name: int(count) for name, count in _COUNT.findall(restored["counts"])}


#: Settings that name a place or a door of the served engine.
_OF_THE_SERVED_ENGINE = re.compile(
    r".*_ADDR|MEDULLA_RAFT_.*|GRAPH_SERVICE_(TCP_.*|TLS_.*|SOCKET|PERSIST_DIR)"
)


def _scratch_environment(served: Mapping[str, str], private: Path) -> dict[str, str]:
    """The settings of the served engine without its doors and its state."""
    kept = {
        name: value
        for name, value in served.items()
        if not _OF_THE_SERVED_ENGINE.fullmatch(name)
    }
    return {**kept, "MEDULLA_SECURITY_STATE_DIR": str(private / "security")}


def _last_words(log: Path) -> str:
    """The last line of the engine without the places that it names."""
    lines = log.read_text(errors="replace").split("\n")
    last = next((line for line in reversed(lines) if line.strip()), "it said nothing")
    return re.sub(r"\S*/\S+", "<path>", last.strip())[:300]


def _wait_until_open(
    process: subprocess.Popen[bytes], door: Path, log: Path, limit_s: float
) -> None:
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise EngineBackupError("RESTORE_NOT_SERVED", _last_words(log))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(str(door)) == 0:
                return
        time.sleep(0.25)
    raise EngineBackupError("RESTORE_NOT_SERVED", f"no answer in {limit_s:.0f} s")


def _restore_folder() -> Path:
    try:
        return socket_folder("arbora-restore-", "engine.sock")
    except SocketFolderTooLong as refused:
        raise EngineBackupError("RESTORE_NOT_SERVED", str(refused)) from None


@contextmanager
def scratch_engine(
    server_bin: str, store: Path, served: Mapping[str, str], *, limit_s: float
) -> Iterator[Path]:
    """Start the engine on a restored ``store`` and yield its own private socket.

    It shares nothing with the served engine but the keys: the socket, the state of the
    security checks and the log lie in a folder that is gone afterwards.
    """
    private = _restore_folder()
    try:
        door, log = private / "engine.sock", private / "engine.log"
        with log.open("wb") as output:
            process = subprocess.Popen(  # nosec B603 -- validated server and local args
                [server_bin, "--socket-path", str(door), "--persist-dir", str(store)],
                env=_scratch_environment(served, private),
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        try:
            _wait_until_open(process, door, log, limit_s)
            yield door
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
    finally:
        shutil.rmtree(private, ignore_errors=True)
