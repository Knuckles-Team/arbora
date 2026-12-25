"""What a run and its harness keep about the run (ARBORA-OPS-R867.14, R867.15)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.agent_host.host_port_composition import _as_host
from arbora.api.invoke.attended import with_own_client
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import principal_rule
from arbora.api.mcp.caller import caller_from_session
from arbora.api.ops import memory, run_records
from arbora.api.registry.registry import authorized
from arbora.security.run_rights import without_approvals
from arbora.security.run_tool_subset import bind_run_tool_subset
from tests._eg_fakes import service_session
from tests.api.test_invoke_contract import caller
from tests.api.test_memory_end_time import _Host as MemoryHost

pytestmark = pytest.mark.asyncio
NODE = run_records.envelope_name({"kind": "x"})


def _packed(**said: Any) -> list[int]:
    return list(msgpack.packb(said))


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def send(_context: Any, method: str, params: Any, *, idempotent: bool) -> Any:
        assert idempotent
        calls.append((method, params))
        return {"stored": True}

    monkeypatch.setattr(run_records, "engine_send", send)
    return calls


def _context(host: bool = True) -> Any:
    who = _as_host(run_records.ENVELOPE_OP if host else "memory.write", caller())
    return SimpleNamespace(caller=who, idempotency_key="run:1")


def _result(item: str) -> dict[str, Any]:
    return {
        "work_item_id": item,
        "worker_id": "w",
        "lease_epoch": 1,
        "fencing_token": 2,
        "now_ms": 3,
        "outcome_extension": {},
    }


@pytest.mark.spec("ARBORA-OPS-R867.15")
async def test_the_harness_keeps_its_envelope_and_the_result_of_its_own_run(
    sent: list[Any],
) -> None:
    envelope = {"node_id": NODE, "properties_msgpack": _packed(kind="x")}
    await run_records.handle_envelope_record(_context(), envelope, None)  # type: ignore[arg-type]
    with bind_run_tool_subset((), "item-1"):
        await run_records.handle_result_record(  # type: ignore[arg-type]
            _context(), _result("item-1"), None
        )
    assert [method for method, _ in sent] == [
        "CreateNodeIfAbsent",
        "CommitWorkItemResult",
    ]
    settled = sent[1][1]
    assert (settled["tenant"], settled["idempotency_key"], settled["outcome"]) == (
        caller().tenant,
        "run:1",
        "completed",
    )


@pytest.mark.spec("ARBORA-OPS-R867.15")
async def test_a_model_another_run_and_another_kind_of_record_are_refused(
    sent: list[Any],
) -> None:
    envelope = {"node_id": NODE, "properties_msgpack": _packed(kind="x")}
    typed = {**envelope, "properties_msgpack": _packed(type="ApprovalRule")}
    another = {**envelope, "properties_msgpack": _packed(kind="y")}
    damaged = {**envelope, "properties_msgpack": [193]}
    keep = run_records.handle_envelope_record
    settle = run_records.handle_result_record
    with bind_run_tool_subset((), "item-1"):
        for handler, context, params, code in (
            (keep, _context(), typed, "INVALID_ARGUMENT"),
            (keep, _context(), damaged, "INVALID_ARGUMENT"),
            (keep, _context(), another, "INVALID_ARGUMENT"),
            (settle, _context(), _result("item-2"), "INVALID_ARGUMENT"),
        ):
            with pytest.raises(OperationRefused) as refused:
                await handler(context, params, None)  # type: ignore[arg-type]
            assert refused.value.code == code
    assert not sent


@pytest.mark.spec("ARBORA-OPS-R867.15")
@pytest.mark.parametrize("op", run_records.operations(), ids=lambda op: op.id)
async def test_only_the_host_port_of_a_run_records(op: Any) -> None:
    assert principal_rule(op, _context().caller) is None
    refused = principal_rule(op, _context(host=False).caller)
    assert refused is not None and refused.code == "PRINCIPAL_NOT_ALLOWED"


@pytest.mark.spec("ARBORA-OPS-R867.15")
@pytest.mark.parametrize("op", run_records.operations(), ids=lambda op: op.id)
async def test_a_run_that_works_as_arbora_itself_records_nothing_by_a_tool(
    op: Any,
) -> None:
    """The scheduler of the curator starts such a run; its model names what it likes."""
    session = service_session("tenant", "graph")
    own = replace(session, actor=replace(session.actor, own_process=True))
    asked = caller_from_session(without_approvals(own), credential_kind="session")
    assert asked.own_process
    refused = principal_rule(op, asked)
    assert refused is not None and refused.code == "PRINCIPAL_NOT_ALLOWED"
    assert not authorized(op, asked, policy=lambda _op, _caller: True)

    marked = _as_host(op.id, asked)
    assert principal_rule(op, marked) is None
    kept = with_own_client(op.id, {}, marked, nested=False)
    assert kept.host_record
    assert not with_own_client(op.id, {}, marked, nested=True).host_record


@pytest.mark.spec("ARBORA-OPS-R867.14")
async def test_a_run_keeps_notes_that_only_it_finds_and_that_end() -> None:
    host = MemoryHost()
    note = {"key": "plan", "scope": "run"}
    with bind_run_tool_subset((), "item-1"):
        await host("write", "a", value={"text": "mine"}, **note)
        read = await host("read", **note)
        assert (read["value"], read["scope"]) == ({"text": "mine"}, "run")
        assert read["ends_at_ms"] == host.now + memory._KEPT_S["run"] * 1000
        assert [e["key"] for e in (await host("list", scope="run"))["entries"]] == [
            "plan"
        ]
    with bind_run_tool_subset((), "item-2"):
        assert not (await host("read", **note))["found"]
    for namespace in ("default", "run"):
        assert not (await host("list", namespace=namespace))["entries"]
    with pytest.raises(OperationRefused) as refused:
        await host("write", "b", value={"text": "x"}, **note)
    assert refused.value.details["field"] == "scope"
