"""The curation tick against the real engine (ARBORA-OPS-R958.1)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest

from arbora.knowledge.curator_scheduler import CURATION_LOOP_ID
from tests.test_real_boot import (
    ROLES,
    _a2a,
    _booted_stack,
    _post_op,
    pytestmark,  # noqa: F401 -- the module's heavy-boot marks
)

TICK_DEADLINE_S = 60.0
#: Shorter than the lease, so only a release can pass.
RELEASE_DEADLINE_S = 30.0
TICK_ROLES = tuple({"agent:loop-write", "knowledge:curate"} - set(ROLES))


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    """A host whose operator turned the curation tick on without a curator agent.

    The generated process roles hold neither scope of the tick, so the operator adds both.
    """
    with _booted_stack(
        extra_env={"ARBORA_CURATOR_TICK_S": "2"},
        extra_token_roles=("loops:read", "agent:loop-read"),
        process_token_roles=(*ROLES, *TICK_ROLES),
    ) as booted:
        yield booted


@pytest.mark.spec("ARBORA-OPS-R958.1")
def test_the_engine_accepts_each_request_of_a_tick(stack: dict[str, Any]) -> None:  # noqa: F811
    """The claim, the inputs and the release are taken; no agent runs and no lease stays."""
    deadline = time.monotonic() + TICK_DEADLINE_S
    while "curation tick failed for a tenant" not in stack["logs"]():
        assert time.monotonic() < deadline, stack["logs"]()
        time.sleep(1.0)
    logs = stack["logs"]()
    # The engine took the claim and the inputs. The run itself needs a confirmation that
    # no schedule can give, so arbora refused it before it started.
    assert "curation claim failed" not in logs
    refused = "CONFIRMATION_REQUIRED autonomy_require_confirmation"
    assert f"curation tick failed for a tenant: {refused}" in logs, logs

    tasks = _a2a(stack, "tasks/list", {}, stack["token"]).json()["result"]
    assert not tasks.get("tasks"), tasks
    # A held lease reads "running" and lasts a minute; a released one reads "orphaned".
    free = time.monotonic() + RELEASE_DEADLINE_S
    while True:
        answer = _post_op(
            stack, "evolution.loops.status", {"loop_id": CURATION_LOOP_ID}
        )
        if answer["result"]["value"]["state"] == "orphaned":
            break
        assert time.monotonic() < free, answer
        time.sleep(0.2)
