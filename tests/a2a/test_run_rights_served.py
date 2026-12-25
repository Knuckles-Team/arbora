"""An agent run and a run that is taken up again decide nothing (ARBORA-IDENTITY-R004.1).

The person signed in at a provider and holds every right that decides an approval.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.security.session import use_session
from tests.a2a.test_checkpoint_resume_served import (  # noqa: F401
    Host,
    _interrupted_run,
    _reclaim_after_expiry,
    _world,
    lenient_decode,
)
from tests.a2a.test_operation_bridge import session
from tests.security._signed_in import DECIDING, approver

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.1")

SCOPES = frozenset({"kg:read", "kg:write", "identity:delegate"}) | (
    DECIDING & approver().scopes
)


def test_the_first_attempt_of_an_agent_run_decides_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, store, checkpoints, clock = _world(monkeypatch)
    who = session(SCOPES)

    async def scenario() -> list[Any]:
        with use_session(who):
            host = Host(engine, store, checkpoints, "write", clock)
            await _interrupted_run(host)
            return host.executor.sessions

    (seen,) = asyncio.run(scenario())
    assert who.scopes - seen.scopes == DECIDING & who.scopes


def test_a_run_that_is_taken_up_again_decides_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = _reclaim_after_expiry(monkeypatch, lambda *_: None, scopes=SCOPES)
    (seen,) = out["sessions"]
    assert seen.delegation_id is not None
    assert SCOPES - seen.scopes == DECIDING & SCOPES
