"""The backup command against the installed engine (ARBORA-DEPLOY-R615)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests import test_real_boot as real_boot
from tests.test_real_boot import (
    AUDIENCE,
    BOOT_TIMEOUT_S,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _admit_process_identity,
    _heavy_engine_slot,
    _server_binary,
    _wait,
)

pytestmark = [*real_boot.pytestmark, pytest.mark.spec("ARBORA-DEPLOY-R615")]

NODES = 250
PRIVATE_NOTE = "private:0"


class _Door:
    """The socket of a running engine, opened as the process identity."""

    socket: Path
    secret: str
    env: dict[str, str]

    async def _client(self) -> Any:
        from medulla import MedullaClient

        return await MedullaClient.connect(
            socket_path=str(self.socket),
            auth_secret=self.secret,
            graph_name=TENANT_GRAPH,
            verified_context={
                "principal": PROCESS_SUBJECT,
                "tenant": TENANT,
                "audience": AUDIENCE,
                "agent_id": PROCESS_SUBJECT,
                "roles": [],
                "scopes": ["kg:read", "kg:write", "kg:admin"],
                "policy_version": POLICY_VERSION,
                "delegation": [],
            },
        )

    async def write(self) -> None:
        from arbora.semantic_provisioning import ensure_tenant_graph

        client = await self._client()
        try:
            await ensure_tenant_graph(client, TENANT_GRAPH)
            for index in range(NODES):
                note = {"type": "Note", "n": index, "_shared_scope": "org"}
                await client.nodes.add(f"note:{index}", note)
            # Nobody but its writer, the process, may ever read this one.
            await client.nodes.add(PRIVATE_NOTE, {"type": "PrivateNote", "n": 0})
        finally:
            await client.close()

    async def counted(self, label: str = "Note") -> int:
        client = await self._client()
        try:
            rows = await client.query.cypher_read(
                f"MATCH (n) WHERE n.type = '{label}' RETURN count(n) AS notes"
            )
        finally:
            await client.close()
        return int(rows[0]["notes"])


class _ServedEngine(_Door):
    """The engine of a booted arbora."""

    def __init__(self, stack: dict[str, Any], archive: Path) -> None:
        self.socket, self.secret = Path(stack["socket_path"]), stack["secret"]
        self.env = {
            **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")},
            "GRAPH_SERVICE_AUTH_SECRET": self.secret,
            "MEDULLA_BACKUP_ROOT": str(archive),
        }


class _Engine(_Door):
    """One engine process over ``store`` whose bundles go to ``archive``."""

    def __init__(
        self, root: Path, store: Path, archive: Path, endpoint: Path | None = None
    ) -> None:
        self.socket = endpoint or root / f"{uuid.uuid4().hex[:8]}.sock"
        self.secret, self.signer_key = "s" * 32, "k" * 32
        self.log = root / "engine.log"
        self.env = {
            **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")},
            "GRAPH_SERVICE_AUTH_SECRET": self.secret,
            "MEDULLA_AUDIENCE": AUDIENCE,
            "MEDULLA_TENANT": TENANT,
            "MEDULLA_POLICY_VERSION": POLICY_VERSION,
            "MEDULLA_REQUIRE_OIDC": "false",
            "MEDULLA_SECURITY_STATE_DIR": str(root / "security"),
            "MEDULLA_BACKUP_ROOT": str(archive),
            "MEDULLA_SIGNER_KEYS_JSON": json.dumps(
                {
                    PROCESS_SUBJECT: {
                        "key": self.signer_key,
                        "allowed_roles": [],
                        "may_grant_system": True,
                    }
                }
            ),
        }
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [
                    _server_binary(),
                    "--socket-path",
                    str(self.socket),
                    "--persist-dir",
                    str(store),
                ],
                env=self.env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        _wait(self._up, timeout=BOOT_TIMEOUT_S, what="the engine", logs=self.logs)

    def logs(self) -> str:
        return self.log.read_text(errors="replace")[-4000:]

    def _up(self) -> bool:
        assert self.process.poll() is None, self.logs()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            # A socket file alone proves nothing: a hard kill leaves one behind.
            return probe.connect_ex(str(self.socket)) == 0

    def stop(self) -> None:
        self.process.terminate()
        self.process.wait(timeout=60)


class _Command:
    """``arbora-production-ops`` as an operator or a schedule starts it."""

    def __init__(self, engine: _Door, root: Path) -> None:
        config = root / "config"
        config.mkdir(exist_ok=True)
        (config / "config.json").write_text(
            json.dumps({"GRAPH_SERVICE_ENDPOINTS": f"unix://{engine.socket}"})
        )
        self.env = {
            **engine.env,
            "ARBORA_CONFIG_DIR": str(config),
            "ARBORA_BACKUP_PRINCIPAL": PROCESS_SUBJECT,
            "ARBORA_BACKUP_TENANT": TENANT,
            "ARBORA_BACKUP_RETENTION_COUNT": "2",
            "AUTH_JWT_AUDIENCE": AUDIENCE,
            "KG_POLICY_VERSION": POLICY_VERSION,
            "MEDULLA_BIN": _server_binary(),
        }

    def run(self, *arguments: str) -> tuple[int, dict[str, Any], str]:
        done = subprocess.run(
            [sys.executable, "-m", "arbora.mcp_server.production_ops_cli", *arguments],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        assert done.stdout.strip(), done.stderr
        return done.returncode, json.loads(done.stdout), done.stderr


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[_Engine, Path, Path]]:
    archive, store = tmp_path / "archive", tmp_path / "store"
    archive.mkdir(mode=0o700)
    store.mkdir()
    with _heavy_engine_slot():
        engine = _Engine(tmp_path, store, archive)
        try:
            asyncio.run(
                _admit_process_identity(engine.socket, engine.secret, engine.signer_key)
            )
            asyncio.run(engine.write())
            yield engine, archive, tmp_path
        finally:
            if engine.process.poll() is None:
                engine.stop()


def test_the_backup_command_ends_with_a_complete_bundle(
    served: tuple[_Engine, Path, Path],
) -> None:
    """The bundle restores into an empty store that holds every row of the first."""
    engine, archive, root = served
    command = _Command(engine, root)
    before = asyncio.run(engine.counted())
    assert before == NODES

    code, report, errors = command.run("backup", "--archive-root", str(archive))
    assert code == 0, f"{report}\n{errors}\n{engine.logs()}"
    bundle = archive / report["bundle"]
    assert (bundle / "MANIFEST.json").is_file()
    assert report["bundled_stores"] and report["stores_not_in_bundle"]
    assert str(root) not in json.dumps(report)

    code, checked, errors = command.run(
        "restore-validate",
        "--archive-root",
        str(archive),
        "--scratch-root",
        str(root / "scratch"),
    )
    assert code == 0, f"{checked}\n{errors}"
    assert checked["bundle"] == report["bundle"]
    assert checked["restored"]["nodes"] >= NODES

    from arbora.deployment.engine_backup import restore_bundle

    engine.stop()
    rebuilt = root / "rebuilt"
    rebuilt.mkdir()
    restore_bundle(_server_binary(), bundle, rebuilt)
    second = _Engine(root, rebuilt, archive)
    try:
        assert asyncio.run(second.counted()) == before
    finally:
        second.stop()


def test_a_refused_restore_names_the_reason_of_the_engine(
    served: tuple[_Engine, Path, Path],
) -> None:
    """A damaged bundle is refused by the engine's tool, and it stays in the archive."""
    engine, archive, root = served
    command = _Command(engine, root)
    code, report, errors = command.run("backup", "--archive-root", str(archive))
    assert code == 0, f"{report}\n{errors}"
    manifest = archive / report["bundle"] / "MANIFEST.json"
    content = json.loads(manifest.read_text())
    manifest.write_text(json.dumps({**content, "format_version": 9999}))

    code, refused, _ = command.run(
        "restore-validate",
        "--archive-root",
        str(archive),
        "--scratch-root",
        str(root / "scratch"),
    )
    assert code == 1
    assert refused["error_code"] == "RESTORE_REFUSED"
    assert manifest.is_file()


def test_the_engine_starts_over_the_socket_file_of_a_hard_kill(
    served: tuple[_Engine, Path, Path],
) -> None:
    """The socket folder outlives the pod, so an old file must not block the start."""
    engine, archive, root = served
    engine.process.kill()
    engine.process.wait(timeout=60)
    assert engine.socket.is_socket()
    second = _Engine(root, root / "store", archive, endpoint=engine.socket)
    try:
        assert asyncio.run(second.counted()) == NODES
    finally:
        second.stop()


def _ready(stack: dict[str, Any]) -> bool:
    import httpx

    try:
        answer = httpx.get(f"{stack['base_url']}/health/ready", timeout=5)
    except httpx.HTTPError:
        return False
    return answer.status_code == 200


def _served_notes(stack: dict[str, Any], label: str = "Note") -> list[Any]:
    """Every note of the label as a person reads it through arbora."""
    params = {"label": label, "limit": 2 * NODES}
    answer = real_boot._post_op(stack, "eg.graph.GetNodesByLabel", params)
    assert answer["ok"] is True, answer
    return sorted(answer["result"], key=lambda row: json.dumps(row, sort_keys=True))


def test_arbora_starts_on_the_restored_store_and_answers_from_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.deployment.engine_backup import restore_bundle

    archive = tmp_path / "archive"
    archive.mkdir(mode=0o700)
    monkeypatch.setenv("MEDULLA_BACKUP_ROOT", str(archive))
    inherited = real_boot._INHERITED_ENV | {"MEDULLA_BACKUP_ROOT"}
    monkeypatch.setattr(real_boot, "_INHERITED_ENV", inherited)
    with real_boot._booted_stack(private_root=tmp_path) as stack:
        [store] = tmp_path.glob("gos-boot-*/store")
        engine = _ServedEngine(stack, archive)
        asyncio.run(engine.write())
        before = _served_notes(stack)
        assert len(before) == NODES
        assert _served_notes(stack, "PrivateNote") == []
        assert asyncio.run(engine.counted("PrivateNote")) == 1

        command = _Command(engine, tmp_path)
        code, report, errors = command.run("backup", "--archive-root", str(archive))
        assert code == 0, f"{report}\n{errors}"
        rebuilt = tmp_path / "rebuilt"
        rebuilt.mkdir()
        restore_bundle(_server_binary(), archive / report["bundle"], rebuilt)

        # The first store is gone: a hard kill writes nothing more into its folder.
        serving = stack["diagnostics"].processes[0]
        serving.kill()
        serving.wait(timeout=60)
        store.rename(tmp_path / "lost")
        rebuilt.rename(store)
        stack["restart_engine"]()
        stack["restart_arbora"]()
        _wait(
            lambda: _ready(stack),
            timeout=BOOT_TIMEOUT_S,
            what="arbora serving on the restored store",
            logs=stack["logs"],
        )
        # Each reads exactly what it read before: the person no private row, its writer all.
        assert _served_notes(stack) == before
        assert _served_notes(stack, "PrivateNote") == []
        assert asyncio.run(engine.counted("PrivateNote")) == 1
