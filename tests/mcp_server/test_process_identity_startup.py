"""The served process refuses at start when the engine does not hold it as System."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.mcp_server.process_identity import (
    ProcessIdentityNotSystem,
    process_identity_startup,
    role_name,
)


class _Consensus:
    def __init__(self, identity: Any) -> None:
        self.identity = identity
        self.asked: list[str] = []

    async def get_identity(self, agent_id: str) -> Any:
        self.asked.append(agent_id)
        return self.identity


class _Engine:
    def __init__(self, identity: Any) -> None:
        self.consensus = _Consensus(identity)


def _start(identity: Any, *, anonymous: bool = False) -> _Engine:
    engine = _Engine(identity)

    async def client() -> _Engine:
        return engine

    asyncio.run(process_identity_startup(client, "proc-1", anonymous=anonymous)())
    return engine


def test_a_system_process_identity_starts() -> None:
    engine = _start({"agent_id": "proc-1", "role": "System", "teams": [], "roles": []})
    assert engine.consensus.asked == ["proc-1"]


@pytest.mark.parametrize(
    ("identity", "said"),
    [
        (None, "is not registered"),
        (
            {"agent_id": "proc-1", "role": "Agent", "teams": [], "roles": []},
            "registered as Agent",
        ),
        (
            {
                "agent_id": "proc-1",
                "role": {"Manager": {"subordinates": []}},
                "roles": [],
            },
            "registered as Manager",
        ),
    ],
)
def test_any_other_process_identity_refuses_at_start_naming_the_fix(
    identity: Any, said: str
) -> None:
    with pytest.raises(ProcessIdentityNotSystem) as refused:
        _start(identity)
    text = str(refused.value)
    assert "proc-1" in text and said in text and "may_grant_system" in text


def test_the_anonymous_local_sandbox_is_not_asked() -> None:
    engine = _start(None, anonymous=True)
    assert engine.consensus.asked == []


def test_a_role_that_is_not_a_known_shape_is_no_role() -> None:
    assert role_name({"role": 3}) is None
    assert role_name(None) is None
