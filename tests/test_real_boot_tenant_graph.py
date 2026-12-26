"""The graph that a fresh start creates serves the people of its tenant (ARBORA-HOST-R045)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.identity.engine_admin import EngineIdentityAdmin
from arbora.security.request_identity import tenant_graph_name
from arbora.semantic_provisioning import ensure_tenant_graph
from tests import test_real_boot as boot

pytestmark = boot.pytestmark

OTHER = "other"
FOREIGN = f"tenant__{OTHER}____commons__"
MEMBER = "usr:member"
STRANGER = "usr:stranger"
ORDINARY = ["graph:read", "kg:read", "kg:write", "node:read", "node:write"]


def _claims(principal: str, scopes: list[str], tenant: str) -> dict[str, Any]:
    return {
        "principal": principal,
        "agent_id": principal,
        "tenant": tenant,
        "audience": boot.AUDIENCE,
        "policy_version": boot.POLICY_VERSION,
        "roles": scopes,
        "scopes": scopes,
        "delegation": [],
    }


async def _as(
    stack: dict[str, Any],
    claims: dict[str, Any],
    graph: str,
    call: Callable[[Any], Awaitable[Any]],
) -> Any:
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=graph,
        verified_context=claims,
    )
    try:
        return await call(client)
    finally:
        await client.close()


async def _add_people(stack: dict[str, Any]) -> None:
    """Two people of the directory with the same scopes; one holds the tenant role."""
    claims = _claims(boot.PROCESS_SUBJECT, ["identity:admin"], boot.TENANT)
    admin = EngineIdentityAdmin(graph=boot.TENANT_GRAPH)

    async def add(client: Any) -> None:
        for person in (MEMBER, STRANGER):
            request = {
                "kind": "human",
                "principal_id": person,
                "username": person.removeprefix("usr:"),
                "roles": ["user"],
            }
            await admin.identity(
                client, claims, "user", "create", request, expect="principal"
            )
        grant = {
            "principal_id": MEMBER,
            "role_id": f"tenant:{boot.TENANT}",
            "change": "add",
        }
        await admin.identity(
            client, claims, "access", "change_user_role", grant, expect="done"
        )

    await _as(stack, claims, boot.TENANT_GRAPH, add)


async def _create_foreign_graph(stack: dict[str, Any]) -> None:
    """The other tenant's administrator makes its graph and leaves one node there."""
    from medulla.generated.cluster import send_create_graph

    claims = _claims(boot.PROCESS_SUBJECT, ["kg:admin"], OTHER)

    async def create(client: Any) -> None:
        await send_create_graph(
            client,
            {"graph_name": FOREIGN, "graph_type": "Tenant"},
            FOREIGN,
            idempotency_key="test:foreign-graph",
        )
        await client.nodes.add("note:theirs", {"type": "Note"})

    await _as(stack, claims, FOREIGN, create)


@contextlib.contextmanager
def _engine(root: Path, tenant: str) -> Iterator[dict[str, Any]]:
    """An engine for ``tenant`` over the store in ``root``; one engine serves one tenant."""
    secret, folder = uuid.uuid4().hex, Path(tempfile.mkdtemp(prefix="eg-", dir="/tmp"))
    signer_key = uuid.uuid4().hex
    signer = {"key": signer_key, "allowed_roles": [], "may_grant_system": True}
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "GRAPH_SERVICE_AUTH_SECRET": secret,
        "MEDULLA_AUDIENCE": boot.AUDIENCE,
        "MEDULLA_TENANT": tenant,
        "MEDULLA_POLICY_VERSION": boot.POLICY_VERSION,
        "MEDULLA_REQUIRE_OIDC": "false",
        "MEDULLA_SECURITY_STATE_DIR": str(root / "security"),
        "MEDULLA_SIGNER_KEYS_JSON": json.dumps({boot.PROCESS_SUBJECT: signer}),
    }
    path, log = folder / "eg.sock", root / f"{tenant}.log"
    command = [boot._server_binary(), "--socket-path", str(path), "--persist-dir"]
    with log.open("wb") as out:
        process = subprocess.Popen(
            [*command, str(root / "store")], env=env, stdout=out, stderr=out
        )

        def up() -> bool:
            assert process.poll() is None, log.read_text(errors="replace")[-3000:]
            return path.exists()

        try:
            boot._wait(up, timeout=boot.BOOT_TIMEOUT_S, what=f"the engine of {tenant}")
            yield {"socket_path": str(path), "secret": secret, "signer_key": signer_key}
        finally:
            process.terminate()
            process.wait(timeout=60)
            shutil.rmtree(folder, ignore_errors=True)


async def _use(
    stack: dict[str, Any], person: str, graph: str, tenant: str = boot.TENANT
) -> bool:
    """Write one node as ``person`` and read it back."""

    async def use(client: Any) -> bool:
        await client.nodes.add(f"note:{person}", {"type": "Note"})
        return bool(await client.nodes.has(f"note:{person}"))

    return await _as(stack, _claims(person, ORDINARY, tenant), graph, use)


async def _check(stack: dict[str, Any]) -> None:
    from medulla import EngineResponseError

    await _add_people(stack)
    assert await _use(stack, MEMBER, boot.TENANT_GRAPH) is True
    for person, graph in (
        (STRANGER, boot.TENANT_GRAPH),
        (MEMBER, "__control__"),
    ):
        with pytest.raises(EngineResponseError) as refused:
            await _use(stack, person, graph)
        assert refused.value.code == "ACCESS_DENIED", (person, graph)


# spec: ARBORA-HOST-R045
@pytest.mark.spec("ARBORA-HOST-R045")
def test_the_tenant_role_alone_opens_the_tenant_graph() -> None:
    with boot._booted_stack() as stack:
        asyncio.run(_check(stack))


async def _check_foreign(stack: dict[str, Any]) -> None:
    """A member of this tenant neither reads nor writes the graph of the other one."""
    from medulla import EngineResponseError

    await _add_people(stack)

    async def read(client: Any) -> Any:
        return await client.nodes.has("note:theirs")

    async def write(client: Any) -> Any:
        return await client.nodes.add("note:mine", {"type": "Note"})

    member = _claims(MEMBER, ORDINARY, boot.TENANT)
    for call in (read, write):
        with pytest.raises(EngineResponseError) as refused:
            await _as(stack, member, FOREIGN, call)
        assert refused.value.code == "ACCESS_DENIED"
    # Naming the other tenant instead is refused before any graph is looked at.
    with pytest.raises(EngineResponseError) as mismatch:
        await _as(stack, _claims(MEMBER, ORDINARY, OTHER), FOREIGN, read)
    assert mismatch.value.code == "AUTH_TENANT_MISMATCH"


# spec: ARBORA-HOST-R045
@pytest.mark.spec("ARBORA-HOST-R045")
def test_the_graph_of_another_tenant_stays_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The store holds a graph of each tenant; the engine serves the one it runs for."""
    with boot._heavy_engine_slot(), tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "store").mkdir()
        with monkeypatch.context() as other, _engine(root, OTHER) as stack:
            other.setattr(boot, "TENANT", OTHER)
            where = (Path(stack["socket_path"]), stack["secret"], stack["signer_key"])
            asyncio.run(boot._admit_process_only(*where))
            asyncio.run(_create_foreign_graph(stack))
        with _engine(root, boot.TENANT) as stack:
            socket, secret = Path(stack["socket_path"]), stack["secret"]
            asyncio.run(boot._initialize_tenant_identity(socket, secret))
            asyncio.run(_check_foreign(stack))


@pytest.mark.spec("ARBORA-HOST-R045")
@pytest.mark.parametrize("tenant", ["Acme Corp", "0f8fad5b-d9cb-469f", "acme.example"])
def test_every_tenant_gets_the_graph_that_the_engine_keeps_for_it(
    monkeypatch: pytest.MonkeyPatch, tenant: str
) -> None:
    """The name that arbora builds is the one that the engine admits for this tenant."""
    monkeypatch.setattr(boot, "TENANT", tenant)
    graph = tenant_graph_name(tenant)
    claims = _claims(boot.PROCESS_SUBJECT, ["kg:admin", "graph:read"], tenant)

    async def created(client: Any) -> list[bool]:
        return [await ensure_tenant_graph(client, graph) for _ in range(2)]

    with boot._heavy_engine_slot(), tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "store").mkdir()
        with _engine(Path(folder), tenant) as stack:
            where = (Path(stack["socket_path"]), stack["secret"], stack["signer_key"])
            asyncio.run(boot._admit_process_only(*where))
            assert asyncio.run(_as(stack, claims, graph, created)) == [True, False]
