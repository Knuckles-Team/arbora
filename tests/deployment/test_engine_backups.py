"""The engine has a private folder for backups in every deployment (ARBORA-OPS-R024.5)."""

from __future__ import annotations

import asyncio
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.composition import (
    EngineAttachments,
    ensure_local_engine,
    local_engine_config,
)
from tests.deployment.test_engine_time_limits import IMAGE, _pod
from tests.deployment.test_helm_daemon_sidecar import _deployment
from tests.deployment.test_helm_extensions import _render

pytestmark = pytest.mark.spec("ARBORA-OPS-R024.5")


async def _backup_and_restore(address: str) -> tuple[Any, Any]:
    from medulla import MedullaClient
    from medulla.generated import send_by_id

    client = await MedullaClient.connect(tcp_addr=address, auth_mode="none")
    try:
        backup = {"destination": "backup-1", "label": "test"}
        saved = await send_by_id(client, "Backup", backup, "__commons__")
        restore = {"source": "backup-1", "target_shards": 1}
        return saved, await send_by_id(client, "Restore", restore, "__commons__")
    finally:
        await client.close()


@pytest.mark.real_boot
def test_the_engine_that_arbora_starts_takes_and_prepares_a_backup(
    tmp_path: Path,
    runtime_dir: Path,
    free_port: Callable[[], int],
    attachments: EngineAttachments,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_AUTH_MODE", "none")
    config = local_engine_config(
        RuntimeConfig(), port=free_port(), persist_dir=tmp_path / "engine"
    )
    endpoint = ensure_local_engine(config, attachments)
    saved, prepared = asyncio.run(_backup_and_restore(endpoint.address))
    assert saved and prepared
    folder = tmp_path / "engine-backups"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert [entry.name for entry in folder.iterdir()] == ["backup-1"]


def _engine(documents: list[dict[str, Any]], shared: bool) -> dict[str, Any]:
    """The engine's container: in its own pod, or beside arbora."""
    if shared:
        (engine,) = _pod(documents, "StatefulSet")["containers"]
        return engine
    pod = _deployment(documents)["spec"]["template"]["spec"]
    (engine,) = (c for c in pod["initContainers"] if c["name"] == "engine")
    return engine


def _engine_settings(documents: list[dict[str, Any]]) -> dict[str, str]:
    maps = (d for d in documents if d["kind"] == "ConfigMap")
    return next(d["data"] for d in maps if d["metadata"]["name"].endswith("-engine"))


def _volumes_of(engine: dict[str, Any], folder: str) -> list[str]:
    """The mounts of the engine that hold the folder."""
    mounts = [m["mountPath"] for m in engine["volumeMounts"]]
    return [m for m in mounts if folder.startswith(f"{m}/")]


@pytest.mark.parametrize("shared", [False, True])
def test_the_chart_gives_the_engine_its_backup_folder(
    tmp_path: Path, shared: bool
) -> None:
    values: dict[str, Any] = {"arbora": IMAGE}
    if shared:
        values["topology"] = "out-of-process-shared"
        values["engine"] = {"tls": {"secretName": "fixture-engine-tls"}}
    documents = _render(tmp_path, values)
    engine = _engine(documents, shared)
    folder = _engine_settings(documents)["MEDULLA_BACKUP_ROOT"]
    store = engine["command"][engine["command"].index("--persist-dir") + 1]
    assert folder != store and not folder.startswith(f"{store}/")
    # The folder is on the volume that keeps the store.
    assert _volumes_of(engine, folder) == _volumes_of(engine, store)
    assert 'chmod 700 "$MEDULLA_BACKUP_ROOT"' in engine["command"][2]
