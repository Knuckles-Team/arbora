"""The credential that one host command makes for itself (ARBORA-IDENTITY-R013.5)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import identity_cli
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.identity import cli
from arbora.security import anonymous

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R013.5")


def _session() -> Any:
    claims = {
        "principal": "p",
        "tenant": "t",
        "agent_id": "p",
        "roles": list(PROCESS_IDENTITY_ROLES),
        "scopes": list(PROCESS_IDENTITY_ROLES),
        "delegation": ["p", "agent:x"],
    }
    return SimpleNamespace(actor=None, engine_verified_context=lambda: dict(claims))


@pytest.mark.parametrize("command", cli.PENDING_COMMANDS)
def test_a_run_holds_only_what_its_command_needs(command: str) -> None:
    claims = identity_cli._run_claims(_session(), command)
    also = {
        "setup": {"identity:authenticate"},
        "transition": {"identity:authenticate"},
        "add-approver": {"security:audit-write"},
    }
    assert set(claims["scopes"]) == {"identity:admin"} | also.get(command, set())
    assert (claims["principal"], claims["roles"], claims["delegation"]) == ("p", [], [])


def test_a_run_ends_after_its_time() -> None:
    now = [100.0]
    sent: list[str] = []

    async def identity(client: Any, _claims: Any, _family: str, op: str) -> None:
        assert client == "connection"
        sent.append(op)

    async def connect() -> str:
        sent.append("connect")
        return "connection"

    port = identity_cli._OneRun(
        SimpleNamespace(identity=identity), connect, lambda: now[0]
    )
    asyncio.run(port.identity(None, {}, "user", "list"))
    asyncio.run(port.identity(None, {}, "user", "list"))
    now[0] += identity_cli.RUN_SECONDS
    with pytest.raises(cli.CommandRefused, match="RUN_EXPIRED"):
        asyncio.run(port.identity(None, {}, "access", "upsert_role"))
    assert sent == ["connect", "list", "list"]


def test_without_credentials_nothing_is_added(monkeypatch: pytest.MonkeyPatch) -> None:
    claims = {"principal": "anonymous", "auth_mode": "none", "scopes": ["kg:read"]}
    monkeypatch.setattr(anonymous, "session_context", lambda _session: dict(claims))
    assert identity_cli._run_claims(None, "claim") == claims
