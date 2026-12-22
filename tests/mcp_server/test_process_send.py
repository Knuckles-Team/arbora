"""Arbora's own questions name arbora, whoever is calling (ARBORA-OPS-R036.2)."""

from __future__ import annotations

from typing import Any

import medulla.generated as generated
import pytest

from arbora.epistemic import EpistemicClientPool
from arbora.mcp_server.process_send import process_sender
from tests.test_epistemic_adapter import Client, context

PERSON = {"principal": "usr:ada", "tenant": "tenant:a"}


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
@pytest.mark.parametrize("fails", [False, True])
async def test_a_question_inside_a_persons_call_is_asked_as_the_process(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    clients: list[Client] = []
    asked: list[Any] = []

    async def connect(**kwargs: Any) -> Client:
        clients.append(Client(kwargs["graph_name"], kwargs["verified_context"]))
        return clients[-1]

    async def send_by_id(client: Client, method: str, params: Any, graph: str) -> Any:
        asked.append((client.context["principal"], method, params, graph))
        if fails:
            raise RuntimeError("the engine refused")
        return "record"

    monkeypatch.setattr(generated, "send_by_id", send_by_id)
    pool = EpistemicClientPool(connect)
    process = context("graph:read")
    send = process_sender(pool, lambda _tenant: process, "graph")
    client: Any = await pool.connected_client(process, "graph")
    with client.use_verified_context(PERSON):
        if fails:
            with pytest.raises(RuntimeError, match="refused"):
                await send("Decide", {"request": 1}, "tenant:a")
        else:
            assert await send("Decide", {"request": 1}, "tenant:a") == "record"
        assert client.context == PERSON  # the handler goes on as the person
    [question] = asked
    assert question == (
        process.to_claims()["principal"],
        "Decide",
        {"request": 1},
        "graph",
    )
    assert question[0] != PERSON["principal"]
    await pool.close()
