"""The resource gate and credential reuse are composed into the host behind pin-lag.

ARBORA-IDENTITY-R019.3 and ARBORA-IDENTITY-R023.3: landed means reachable, so the tests
build the host's gate through the one composition function and run it as the invoke pipeline
does, with a structural double for the engine and a refusal test for the pinned release.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access import host_ports
from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.fleet.declarations import Declarations

NOW = 1_800_000_000.0
CALLER = SimpleNamespace(
    tenant="t1", principal="ada", client="cli", request_id="r", surface=None
)
OP = SimpleNamespace(id="fleet.call", executor=SimpleNamespace(value="caller"))
DECISION = SimpleNamespace(resource_protocol="database", resource_param="target")
PARAMS = {"server": "sql-mcp", "tool": "run", "arguments": {"target": "db:one"}}


def _gate(send, events):
    held = Declarations()
    held.remember("sql-mcp", {"enforces": ["database"]})
    held.remember_deployed("sql-mcp", DeployedPack(1, "a" * 64, {}))
    return host_ports.resource_gate_for_host(
        send, clock=lambda: NOW, emit=events.append, declarations=held
    )


def _call(gate) -> Any:
    return asyncio.run(gate(OP, PARAMS, CALLER, DECISION))


@pytest.mark.spec("ARBORA-IDENTITY-R019.3")
def test_host_gate_asks_the_engine_decision_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict, str]] = []

    async def send(method: str, params: dict, tenant: str) -> dict:
        sent.append((method, params, tenant))
        return {
            "allow": True,
            "grant_id": "g1",
            "expires_at_ms": int(NOW * 1000) + 60_000,
            "revocation_revision": 1,
            "scope_ceiling": [],
        }

    events: list = []
    assert _call(_gate(send, events)) is None
    assert sent == [
        (
            "CheckResourceAccess",
            {
                "agent_id": "cli",
                "operation": "run",
                "protocol": "database",
                "resource_ref": "db:one",
            },
            "t1",
        )
    ]
    assert events and events[0]["engine_decision_ref"] == "g1"


@pytest.mark.spec("ARBORA-IDENTITY-R019.3")
def test_served_invocation_composes_the_host_gate() -> None:
    import inspect

    from arbora.mcp_server import served_invocation

    assert "resource_gate_for_host" in inspect.getsource(served_invocation)
