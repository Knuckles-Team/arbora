"""Arbora's own questions name arbora, whoever is calling (ARBORA-OPS-R036.2)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import medulla.generated as generated
import pytest

from arbora.a2a.agent_start import AgentStartRefused, AgentStarts
from arbora.agent_host.changeset_seams import BLOB_CHUNK_BYTES, engine_blob_stager
from arbora.api.domain.fleet.error_budget import Partition
from arbora.epistemic import EpistemicClientPool
from arbora.fleet.capacity_binding import EngineCapacityPort
from arbora.gateway.credential_engine import EngineReceiptSink
from arbora.mcp_server import process_send
from arbora.mcp_server.patient_calls import _comes_again, _refusal
from arbora.mcp_server.process_send import process_sender
from tests.test_epistemic_adapter import Client, context

PERSON = {"principal": "usr:ada", "tenant": "tenant:a"}


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
@pytest.mark.parametrize("fault", [None, RuntimeError, asyncio.CancelledError])
async def test_a_question_inside_a_persons_call_is_asked_as_the_process(
    monkeypatch: pytest.MonkeyPatch, fault: type[BaseException] | None
) -> None:
    clients: list[Client] = []
    asked: list[Any] = []

    async def connect(**kwargs: Any) -> Client:
        clients.append(Client(kwargs["graph_name"], kwargs["verified_context"]))
        return clients[-1]

    async def send_by_id(client: Client, method: str, params: Any, graph: str) -> Any:
        asked.append((client.context["principal"], method, params, graph))
        if fault is not None:
            raise fault
        return "record"

    monkeypatch.setattr(generated, "send_by_id", send_by_id)
    pool = EpistemicClientPool(connect)
    process = context("graph:read")
    send = process_sender(pool, lambda _tenant: process, "graph")
    client: Any = await pool.connected_client(process, "graph")
    with client.use_verified_context(PERSON):
        if fault is not None:
            with pytest.raises(fault):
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


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
async def test_only_the_listed_methods_go_out_as_the_process() -> None:
    send = process_sender(None, lambda _tenant: None, "graph")
    with pytest.raises(PermissionError, match="does not send DeleteNode"):
        await send("DeleteNode", {"node_id": "n"}, "tenant:a")


CELL = {
    "cell_id": "fleet:wiki",
    "tenant_ref": "tenant:a",
    "resource_class": "calls",
    "capacity": 8,
    "epoch": 3,
}
_ANSWERS = {
    "BlobBegin": {"cursor": "blob-1"},
    "BlobCommit": {"digest": "sha256:one"},
    "CapacityStatus": {"cells": [CELL], "leases": []},
    "UpdateCapacityCell": {"decision": "accepted"},
}


@pytest.fixture
async def sent(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[Any, list[tuple[str, str]]]]:
    """The real sender, and who asked which method over it."""
    asked: list[tuple[str, str]] = []

    async def connect(**kwargs: Any) -> Client:
        return Client(kwargs["graph_name"], kwargs["verified_context"])

    async def send_by_id(client: Client, method: str, _params: Any, _graph: str) -> Any:
        asked.append((client.context["principal"], method))
        return _ANSWERS.get(method)

    monkeypatch.setattr(generated, "send_by_id", send_by_id)
    pool = EpistemicClientPool(connect)
    process = context("graph:read")
    yield process_sender(pool, lambda _tenant: process, "graph"), asked
    assert {who for who, _method in asked} == {process.to_claims()["principal"]}
    await pool.close()


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
async def test_the_receipt_of_a_credential_is_written(sent: Any) -> None:
    send, asked = sent
    await EngineReceiptSink(send).record({"tenant": "tenant:a", "allow": True})
    assert [method for _who, method in asked] == ["CredentialReceipt"]


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
async def test_the_capacity_controller_reads_and_sets_its_limits(sent: Any) -> None:
    send, asked = sent
    port = EngineCapacityPort(send, clock_ms=lambda: 1_000)
    cell = await port.cell(Partition("tenant:a", "wiki", "read", "1"))
    assert await port.update_cell(cell, 4) == "accepted"
    await port.throttle_cell(cell, errors=5, requests=9, window_end_ms=1_000)
    assert [method for _who, method in asked] == [
        "CapacityStatus",
        "UpdateCapacityCell",
        "ThrottleCapacityCell",
    ]


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
async def test_a_run_stages_the_files_of_its_changeset(sent: Any) -> None:
    send, asked = sent
    stage = engine_blob_stager(send, lambda _run: "tenant:a")
    staged = await stage("run-1", b"x" * (BLOB_CHUNK_BYTES + 1))
    assert staged == {"digest": "sha256:one", "size": BLOB_CHUNK_BYTES + 1}
    assert [method for _who, method in asked] == [
        "BlobBegin",
        "BlobChunkPut",
        "BlobChunkPut",
        "BlobCommit",
    ]


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
@pytest.mark.real_agent_check
async def test_the_check_of_an_agent_reads_its_entry_and_parts(sent: Any) -> None:
    send, asked = sent
    starts = AgentStarts(send, lambda: "process")
    # The entry is asked and is not there; the refusal of the sender would read otherwise.
    with pytest.raises(AgentStartRefused) as refused:
        await starts.check("somebodys-agent", "tenant:a")
    assert refused.value.reason == "agent_not_found"
    for read in ("current", "history"):
        await send("AgentComponent", {"op": {"op": read, "component_id": "c"}}, "t")
    assert [method for _who, method in asked] == [
        "AgentLibrary",
        "AgentComponent",
        "AgentComponent",
    ]


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("AgentLibrary", {"op": {"operation": "publish", "agent_id": "a"}}),
        ("AgentLibrary", {"op": {"op": "current", "agent_id": "a"}}),
        ("AgentComponent", {"op": {"op": "publish", "component_id": "c"}}),
        ("AgentTemplate", {"op": {"op": "publish", "request": {}}}),
        ("AgentTemplate", {"op": {"op": "retire", "request": {}}}),
        ("AgentTemplate", {"op": {"op": "instantiate", "request": {}}}),
        ("AgentComponent", {"op": "current"}),
        ("AgentComponent", {}),
    ],
)
async def test_no_write_of_an_agent_goes_out_as_the_process(
    method: str, params: dict[str, Any]
) -> None:
    send = process_sender(None, lambda _tenant: None, "graph")
    with pytest.raises(PermissionError, match=f"does not send {method}"):
        await send(method, params, "tenant:a")


# spec: ARBORA-OPS-R036.2
@pytest.mark.spec("ARBORA-OPS-R036.2")
@pytest.mark.real_agent_check
async def test_a_question_that_arbora_may_not_ask_is_a_fault_and_no_try_again(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_send, "PROCESS_READS", {})
    send = process_sender(None, lambda _tenant: None, "graph")
    route = SimpleNamespace(agent_name="papers/librarian", selection_mode="template")
    with pytest.raises(AgentStartRefused) as refused:
        await AgentStarts(send, lambda: "process").check_route(route, "tenant:a")
    told = refused.value.details
    assert told["reason"] == "arbora_may_not_ask" and "retry_after_s" not in told
    assert "ask AgentTemplate current. This is a fault in arbora" in told["next_step"]
    assert ("ERROR", "process_send") in {
        (row.levelname, row.name.rsplit(".", 1)[-1]) for row in caplog.records
    }
    answer = {"error": {"source": "arbora", "details": told}}
    assert not _comes_again({}, _refusal(answer))
