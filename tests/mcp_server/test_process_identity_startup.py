"""The served process refuses at start when the engine does not hold it as System."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

import pytest

from arbora.api.ops.approval_ports import APPROVAL_SCOPES
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.mcp_server.process_identity import (
    ProcessIdentityNotSystem,
    ProcessScopesMissing,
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


def _start(
    identity: Any, *, anonymous: bool = False, scopes: Any = APPROVAL_SCOPES
) -> _Engine:
    engine = _Engine(identity)

    @contextlib.asynccontextmanager
    async def as_process() -> AsyncIterator[_Engine]:
        yield engine

    asyncio.run(
        process_identity_startup(
            as_process, "proc-1", anonymous=anonymous, scopes=scopes
        )()
    )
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


@pytest.mark.spec("ARBORA-OPS-R918.10")
@pytest.mark.parametrize("missing", sorted(APPROVAL_SCOPES))
def test_a_missing_scope_refuses_at_start_and_is_named(missing: str) -> None:
    held = {"kg:admin", *APPROVAL_SCOPES} - {missing}
    with pytest.raises(ProcessScopesMissing) as refused:
        _start({"agent_id": "proc-1", "role": "System"}, scopes=held)
    assert missing in str(refused.value) and "proc-1" in str(refused.value)


def test_the_documented_process_roles_hold_every_approval_scope() -> None:
    assert APPROVAL_SCOPES <= frozenset(PROCESS_IDENTITY_ROLES)


def test_the_anonymous_local_arbora_city_is_not_asked() -> None:
    engine = _start(None, anonymous=True)
    assert engine.consensus.asked == []


def test_a_role_that_is_not_a_known_shape_is_no_role() -> None:
    assert role_name({"role": 3}) is None
    assert role_name(None) is None
