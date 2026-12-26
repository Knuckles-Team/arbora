"""A stored approval counts, because a real engine protects its record (ARBORA-FLEET-R101.33)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.core.settings import RuntimeConfig
from arbora.fleet.launch_gate import (
    command_refusal,
    endpoint_approved,
    endpoint_digest,
)
from arbora.fleet.server_registry import (
    REGISTRATION_LABEL,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
    _without_foreign,
    install_registry_view,
)
from arbora.security.session import use_session
from tests.access.test_approval_decision_real_engine import OWNER, _prepare
from tests.access.test_governance_writers_real_engine import Host
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT_GRAPH

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-FLEET-R101.33"),
]

COMMAND = {"name": "local", "transport": "stdio", "command": "npx", "args": ["-y", "x"]}
SETTINGS = SimpleNamespace(mcp_stdio_prohibited=False)


def _approve(host: Host) -> None:
    """Register and approve one command as the process does it for an administrator."""
    view = ServerRegistryView()
    registry = ServerRegistry(host.engine, view, config=RuntimeConfig())
    registry.load()
    assert view.protected is True
    install_registry_view(view)
    server = ServerRegistration.model_validate(COMMAND)
    registry.register(server, actor=OWNER)
    recorded = registry.get("local")
    assert recorded is not None
    assert command_refusal(recorded, SETTINGS) == "COMMAND_NOT_APPROVED"
    registry.approve_endpoint("local", endpoint_digest(server), actor=OWNER)


def _after_a_restart(host: Host) -> None:
    """A new process reads the approval back, and its record has no foreign owner."""
    view = ServerRegistryView()
    registry = ServerRegistry(host.engine, view, config=RuntimeConfig())
    install_registry_view(view)
    registry.load()
    found = view.get("local")
    assert found is not None and endpoint_approved(found)
    assert command_refusal(found, SETTINGS) == ""


async def _write(host: Host, kind: str) -> None:
    """A person's own generic write of one record."""
    from medulla.generated import send_by_id

    body = msgpack.packb({"type": kind, "node_type": kind, "name": "forged"})
    params = {"node_id": f"forged:{kind}", "properties_msgpack": body}
    async with host.runtime.as_principal(OWNER, "kg:write", "node:write") as client:
        await send_by_id(client, "CreateNodeIfAbsent", params, TENANT_GRAPH)


def _rows(host: Host, label: str) -> list[Any]:
    return list(
        host.engine.query_cypher(
            f"MATCH (n:{label}) RETURN n.id AS id, n._owner AS owner, "
            "n._owner_id AS owner_id",
            {},
        )
    )


async def _scenario(stack: dict[str, Any]) -> None:
    from medulla import EngineResponseError

    host = Host(stack)
    await _prepare(host.runtime, stack["signer_key"])
    with use_session(host.process):
        await asyncio.to_thread(_approve, host)
        await asyncio.to_thread(_after_a_restart, host)
        ours = await asyncio.to_thread(_rows, host, REGISTRATION_LABEL)
    assert ours and _without_foreign(ours) == ours
    with pytest.raises(EngineResponseError, match="POLICY_DENIED"):
        await _write(host, REGISTRATION_LABEL)
    # Where the engine lets a person write, the record names them, and arbora sees it.
    await _write(host, "Note")
    with use_session(host.process):
        theirs = await asyncio.to_thread(_rows, host, "Note")
    assert theirs and _without_foreign(theirs) == []


def test_the_engine_protects_the_registrations() -> None:
    try:
        with _engine_process() as stack:
            asyncio.run(_scenario(stack))
    finally:
        install_registry_view(None)
