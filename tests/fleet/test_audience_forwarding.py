"""Every fleet call path attaches the credential or refuses (ARBORA-IDENTITY-R032.2)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.fleet.child_transport import ChildTransport
from arbora.fleet_tool_call import call_fleet_tool
from arbora.security.actor_context import (
    ActorContext,
    ActorType,
    SessionUse,
    reset_actor,
    set_actor,
)
from arbora.security.forward_credential import ForwardRefused
from tests.fleet._forward_downstream import Downstream

ACTOR = ActorContext(
    actor_id="person-1",
    actor_type=ActorType.HUMAN,
    tenant_id="acme",
    authenticated=True,
    used_by=SessionUse.REQUEST,
)


@pytest.mark.spec("ARBORA-IDENTITY-R032.2")
def test_every_fleet_call_path_attaches_the_credential_or_refuses() -> None:
    server = Downstream("alpha")
    result = asyncio.run(
        call_fleet_tool(
            read_only=False, tool="t", server="alpha", actor=ACTOR, client=server
        )
    )
    assert result == {"ok": 1} and server.accepts(server.bearers[0])

    silent = Downstream("alpha")
    with pytest.raises(ForwardRefused) as refused:
        asyncio.run(
            call_fleet_tool(read_only=False, tool="t", server="alpha", client=silent)
        )
    assert refused.value.code == "FORWARD_ACTOR_MISSING"
    assert not silent.opened  # refused before any network I/O

    cfg = {"name": "beta", "forward_credential": True}
    assert ChildTransport._forward_credential_headers({"name": "beta"}) == {}
    token = set_actor(ACTOR)
    try:
        headers = ChildTransport._forward_credential_headers(cfg)
    finally:
        reset_actor(token)
    assert Downstream("beta").accepts(headers["Authorization"].removeprefix("Bearer "))
    assert not Downstream("alpha").accepts(
        headers["Authorization"].removeprefix("Bearer ")
    )
    with pytest.raises(ForwardRefused) as missing:
        ChildTransport._forward_credential_headers(cfg)
    assert missing.value.code == "FORWARD_ACTOR_MISSING"
