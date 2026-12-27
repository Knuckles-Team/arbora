"""The curation tick against the real engine (ARBORA-OPS-R958.1)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from arbora.knowledge.curator_scheduler import CURATION_LOOP_ID
from tests.test_real_boot import (
    AUDIENCE,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _a2a,
    _booted_stack,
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
        process_token_roles=(*ROLES, *TICK_ROLES),
    ) as booted:
        yield booted


async def _loop_state(stack: dict[str, Any], loop_id: str) -> str:
    """The state of a loop as the engine itself holds it."""
    from medulla import MedullaClient
    from medulla.generated import send_by_id

    from arbora.api.ops.engine_calls import decode

    scopes = ["agent:loop-read"]
    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": scopes,
            "scopes": scopes,
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        op = {"op": {"op": "get", "loop_id": loop_id}}
        return str(
            decode(await send_by_id(client, "Loops", op, TENANT_GRAPH))["instance"][
                "state"
            ]
        )
    finally:
        await client.close()


@pytest.mark.spec("ARBORA-OPS-R958.1")
def test_the_engine_accepts_each_request_of_a_tick(stack: dict[str, Any]) -> None:  # noqa: F811
    """The claim, the inputs and the release are taken; no agent runs and no lease stays."""
    deadline = time.monotonic() + TICK_DEADLINE_S
    # The engine took the claim and the inputs. The run itself needs a confirmation that
    # no schedule can give, so arbora refused it before it started. A tick while arbora
    # still publishes its schemas gets no verdict; the next one does.
    refused = "CONFIRMATION_REQUIRED autonomy_require_confirmation"
    while f"curation tick failed for a tenant: {refused}" not in stack["logs"]():
        assert time.monotonic() < deadline, stack["logs"]()
        time.sleep(1.0)
    assert "curation claim failed" not in stack["logs"]()

    tasks = _a2a(stack, "tasks/list", {}, stack["token"]).json()["result"]
    assert not tasks.get("tasks"), tasks
    # A held lease reads "running" and lasts a minute; a released one reads "orphaned".
    free = time.monotonic() + RELEASE_DEADLINE_S
    while True:
        state = asyncio.run(_loop_state(stack, CURATION_LOOP_ID))
        if state == "orphaned":
            break
        assert time.monotonic() < free, state
        time.sleep(0.2)
