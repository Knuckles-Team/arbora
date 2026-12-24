"""A connector call that only reads needs no effect record (ARBORA-OPS-R036.7)."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest

from arbora.api.domain.mcp_server.effect_journal import EgEffectJournal
from arbora.api.registry import Confirm, Effect
from arbora.security.operation_result import OpResult
from tests.api.test_invoke_contract import operation, run, setup_services
from tests.api.test_invoke_governance import fleet_decision


def _composed(effect: Effect, confirm: Confirm = Confirm.NONE) -> Any:
    async def decided(*_: Any) -> Any:
        return fleet_decision(effect=effect, confirm=confirm)

    return setup_services(operation(id="fleet.call"), fleet_effect=decided)


@pytest.mark.spec("ARBORA-OPS-R036.7")
def test_a_read_without_a_key_reads_again_and_is_in_the_audit() -> None:
    services, runtime, audit, journal, _ = _composed(Effect.READ)
    answers = [run(services, op_id="fleet.call") for _ in range(2)]
    assert [answer.code for answer in answers] == ["OK", "OK"]
    assert len(runtime.calls) == 2 and journal.rows == {}
    entries = {answer.details["audit_ref"] for answer in answers}
    assert len(entries) == 2 and "" not in entries
    assert len(audit.events) >= 4  # each call reserves its entry and closes it


@pytest.mark.spec("ARBORA-OPS-R036.7")
def test_a_read_with_a_key_answers_what_it_answered() -> None:
    services, runtime, _, journal, _ = _composed(Effect.READ)
    for _ in range(2):
        assert run(services, op_id="fleet.call", idempotency_key="one").code == "OK"
    assert len(runtime.calls) == 1 and len(journal.completions) == 1


@pytest.mark.spec("ARBORA-OPS-R036.7")
@pytest.mark.parametrize("effect", [Effect.WRITE, Effect.DESTRUCTIVE])
def test_a_call_that_may_change_something_never_runs_without_its_record(
    effect: Effect,
) -> None:
    confirm = Confirm.PLAN if effect is Effect.DESTRUCTIVE else Confirm.NONE
    services, runtime, _, journal, _ = _composed(effect, confirm)
    answer = run(services, op_id="fleet.call", idempotency_key="one")
    recorded = len(journal.completions)
    assert recorded == len(runtime.calls)
    assert recorded == (1 if effect is Effect.WRITE else 0), answer


class _WorkItems:
    """The engine's work items, with the names of the calls."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.compared: dict[str, Any] = {}

    async def submit(self, request: Any) -> dict[str, Any]:
        self.calls.append("submit")
        self.metadata = request["metadata"]
        return {"created": True}

    async def claim(self, _request: Any) -> dict[str, Any]:
        self.calls.append("claim")
        return {"claimed": True, "lease_epoch": 1, "fencing_token": 7}

    async def cas_metadata(self, **request: Any) -> dict[str, str]:
        self.calls.append("cas")
        self.compared = request
        same = request["expected_metadata"] == self.metadata
        return {"outcome": "applied" if same else "conflict"}

    async def commit_result(self, *, outcome: str, **_: Any) -> dict[str, str]:
        self.calls.append("commit")
        return {"outcome": outcome}


class _Client:
    graph_name = "g"

    def __init__(self, items: _WorkItems) -> None:
        self.work_items = items

    def use_verified_context(self, _claims: Any) -> Any:
        return contextlib.nullcontext()


@pytest.mark.spec("ARBORA-OPS-R036.7")
def test_an_effect_ends_without_a_read_and_the_engine_compares() -> None:
    items = _WorkItems()
    claims = dict.fromkeys(("agent_id", "principal", "audience", "policy_version"), "p")
    client = _Client(items)

    async def connected() -> Any:
        return client

    journal = EgEffectJournal(connected, claims=lambda: {**claims, "tenant": "t"})

    async def effect() -> None:
        held = await journal.reserve("key", "binding")
        await journal.complete(held.reference, OpResult({"done": True}))
        items.metadata = {"binding": "another"}
        with pytest.raises(RuntimeError):
            await journal.complete(held.reference, OpResult({"done": True}))

    asyncio.run(effect())
    assert items.calls == ["submit", "claim", "cas", "commit", "cas"]
    assert items.compared["expected_lease"]["fencing_token"] == 7
    assert items.compared["expected_status"] == ["leased", "running"]
