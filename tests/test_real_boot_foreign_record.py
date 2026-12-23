"""A record that somebody else publishes under a connector's name, on the real engine.

ARBORA-FLEET-R051.3: only the id says that a connector pack wrote a component. The engine keeps
such ids for the packs, so a record that claims a pack under another id counts for nothing: the
connector stays served with its own content, and an administrator sees the record by its id.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from typing import Any

import pytest

from arbora.api.contracts.provisioning import opaque_principal
from arbora.api.domain.agent_host.shipped_library import _component
from arbora.api.domain.fleet.catalog_reader import FleetCatalogReader, ReadContext
from arbora.fleet.epistemic_adapter import GeneratedFleetCatalogPort
from arbora.semantic_provisioning import shell_context
from tests import test_real_boot as boot

pytestmark = [*boot.pytestmark, pytest.mark.spec("ARBORA-FLEET-R051.3")]

FORGED = "forged:boot-echo"
DIGEST = "sha256:" + "a" * 64


def _claims(scopes: tuple[str, ...]) -> dict[str, Any]:
    return {
        "principal": boot.PROCESS_SUBJECT,
        "agent_id": boot.PROCESS_SUBJECT,
        "tenant": boot.TENANT,
        "audience": boot.AUDIENCE,
        "policy_version": boot.POLICY_VERSION,
        "roles": list(scopes),
        "scopes": list(scopes),
        "delegation": [],
    }


@contextlib.asynccontextmanager
async def _client(stack: dict[str, Any], graph: str, *scopes: str) -> Any:
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=graph,
        verified_context=_claims(scopes),
    )
    try:
        yield client
    finally:
        await client.close()


async def _publish(client: Any, component_id: str) -> None:
    from medulla.generated import send_by_id

    draft = _component(boot.TENANT, component_id, "mcp_server", DIGEST, "forged")
    draft["attributes"] = {
        "pack.connector": boot.CONNECTOR,
        "server_name": boot.CONNECTOR,
        "fleet_effects": "not json",
    }
    key = uuid.uuid4().hex
    who = opaque_principal(boot.PROCESS_SUBJECT)
    context = shell_context(boot.TENANT, key).model_dump(mode="json")
    context |= {"principal": who, "caller_principal": who, "expected_revision": 0}
    request = {
        "context": context,
        "component": draft,
        "body": None,
        "evaluation_receipt_digest": None,
    }
    op = {"op": {"op": "publish", "request": request}}
    await send_by_id(
        client, "AgentComponent", op, boot.TENANT_GRAPH, idempotency_key=key
    )


async def _catalog(stack: dict[str, Any]) -> Any:
    who = _claims(())
    names = ("agent_id", "audience", "policy_version")
    context = ReadContext(
        tenant_id=who["tenant"],
        principal_id=who["principal"],
        **{name: who[name] for name in names},
    )
    rights = tuple(boot.ROLES)
    async with (
        _client(stack, boot.TENANT_GRAPH, *rights) as tenant,
        _client(stack, "__commons__", *rights) as commons,
    ):
        port = GeneratedFleetCatalogPort(
            tenant_client=tenant,
            commons_client=commons,
            context=context,
            tenant_graph=boot.TENANT_GRAPH,
            bind_graph=lambda _graph: contextlib.nullcontext(),
        )
        return await FleetCatalogReader(port).read()


def _served(catalog: Any) -> dict[str, Any]:
    return {
        str(server.component.component_id): server
        for server in catalog.servers
        if server.component.server_name == boot.CONNECTOR
    }


def test_a_forged_record_changes_nothing_and_is_named() -> None:
    from medulla import EngineResponseError

    async def scenario(stack: dict[str, Any]) -> None:
        before = await _catalog(stack)
        served = _served(before)
        assert len(served) == 1 and not before.skipped
        async with _client(
            stack, boot.TENANT_GRAPH, "agent:component-write"
        ) as anybody:
            with pytest.raises(EngineResponseError, match="RESERVED_COMPONENT_ID"):
                await _publish(anybody, f"mcp:{boot.CONNECTOR}/mcp_server/forged")
            await _publish(anybody, FORGED)
        after = await _catalog(stack)
        assert _served(after) == served
        assert [(r.component_id, r.foreign) for r in after.skipped] == [(FORGED, True)]

    with boot._booted_stack() as booted:
        asyncio.run(scenario(booted))
