"""What arbora offers can be admitted, and a refusal says why (ARBORA-OPS-R931)."""

from __future__ import annotations

from collections.abc import Iterable
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from medulla import EngineResponseError

from arbora.api.errors import EngineRefusal
from arbora.api.invoke import pipeline
from arbora.api.invoke.pipeline import OperationRefused, OpError
from arbora.api.invoke.pipeline_authority import _effect_authority_valid
from arbora.api.ops import (
    access_service,
    browser,
    bus,
    engine_calls,
    ingest,
    market_detail,
    nested_invoke,
    ontology_objects,
)
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Composite
from arbora.api.registry.offer import not_offered_row
from arbora.core.fleet_errors import ToolNotCallable

pytestmark = pytest.mark.spec("ARBORA-OPS-R931")

TASKS = Path(__file__).parents[2] / "evals" / "mcp-first-try" / "tasks"


def test_no_offered_operation_is_refused_for_how_it_is_declared() -> None:
    ops: Iterable[Any] = get_registry()
    refused = [
        op.id
        for op in ops
        if not _effect_authority_valid(op.effect, op.confirm, op.principals)
    ]
    assert refused == []


def test_the_first_try_tasks_name_offered_operations_only() -> None:
    offered = {op.id for op in get_registry()}
    tasks = [task for file in TASKS.glob("*.yaml") for task in _tasks(file)]
    named = {task["expect"].get("op") for task in tasks} - {None}
    assert len(named) > 100 and named <= offered


@pytest.mark.parametrize(
    ("op_id", "row"),
    [
        ("browser.desktop_action", "ARBORA-HOST-R029"),
        ("bus.dispatch", "ARBORA-OPS-R882"),
        ("ingest.repositories.index", "ARBORA-OPS-R020.2"),
        ("ingest.submissions.create", "ARBORA-OPS-R020.6.13"),
        ("market.forecast.sample", "ARBORA-DATA-MARKET-R008"),
        ("ontology.document.process", "ARBORA-OPS-R908.1"),
    ],
)
def test_an_operation_that_lacks_a_part_is_not_offered(op_id: str, row: str) -> None:
    """The handler names the row that will bring the part."""
    assert op_id not in {op.id for op in get_registry()}
    declared = (browser, bus, ingest, market_detail, ontology_objects)
    op = next(o for module in declared for o in module.operations() if o.id == op_id)
    assert isinstance(op.binding, Composite)
    module, _, name = op.binding.handler.rpartition(".")
    assert not_offered_row(getattr(import_module(module), name)) == row


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_the_receipts_have_one_door_and_it_names_whose_they_are() -> None:
    """The engine's own list takes no person, so nothing could narrow it to one."""
    from medulla.generated import models

    asked = models.MethodFinanceReceiptListParams.model_fields
    assert not {"owner", "person", "principal"} & asked.keys()
    offered = {op.id for op in get_registry()}
    assert "eg.graph.FinanceReceiptList" not in offered
    assert "finance.receipts.list" in offered


def _tasks(file: Path) -> list[dict[str, Any]]:
    held = yaml.safe_load(file.read_text())
    return held if isinstance(held, list) else held.get("tasks", [])


async def test_a_tool_that_nobody_serves_is_an_unknown_tool() -> None:
    async def judge(*_: Any) -> Any:
        raise ToolNotCallable("fleet tool is unavailable")

    op = SimpleNamespace(id="fleet.call")
    services: Any = SimpleNamespace(fleet_effect=judge, config=None)
    answer = await pipeline._effective_op(op, {}, None, services)  # type: ignore[arg-type]
    assert isinstance(answer, OpError) and answer.code == "UNKNOWN_TOOL"


async def test_a_handler_says_that_its_connector_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code = "UNKNOWN_TOOL"

    async def refuse(*_: Any) -> Any:
        raise OperationRefused(code)

    monkeypatch.setattr(nested_invoke, "invoke_registered", refuse)
    with pytest.raises(OperationRefused) as missing:
        await nested_invoke.connector_answer(None, {})
    assert missing.value.details["reason"] == nested_invoke.NOT_CONNECTED
    assert missing.value.details["next_step"]
    code = "POLICY_DENIED"
    with pytest.raises(OperationRefused) as denied:
        await nested_invoke.connector_answer(None, {})
    assert denied.value.code == "POLICY_DENIED"


class _Busy:
    """An engine whose graph other writes move ``times`` times."""

    def __init__(self, times: int) -> None:
        self.left, self.sent = times, 0

    async def send(self, *_: Any, **__: Any) -> dict[str, Any]:
        self.sent += 1
        if self.left:
            self.left -= 1
            raise EngineResponseError("WRITE_CONFLICT", "the graph changed")
        return {"swapped": True}


async def _swap(
    monkeypatch: pytest.MonkeyPatch, engine: _Busy, method: str = "KvCas"
) -> Any:
    import medulla.generated as generated

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(generated, "send_by_id", engine.send)
    monkeypatch.setattr(engine_calls.asyncio, "sleep", no_wait)
    return await engine_calls.send_on_client(None, method, {}, "g", key="k")


async def test_a_swap_that_another_write_overtook_is_sent_again(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    engine = _Busy(3)
    assert await _swap(monkeypatch, engine) == {"swapped": True}
    assert engine.sent == 4
    always = _Busy(99)
    with pytest.raises(EngineRefusal) as refused:
        await _swap(monkeypatch, always)
    assert refused.value.code == "WRITE_CONFLICT" and always.sent == 5
    # The caller gets the code; the operator reads why in the log.
    assert "KvCas: WRITE_CONFLICT the graph changed" in caplog.text
    assert "the graph changed" not in str(refused.value.details)
    once = _Busy(1)
    with pytest.raises(EngineRefusal):
        await _swap(monkeypatch, once, "KvPut")
    assert once.sent == 1


async def test_an_absent_lease_and_a_foreign_plan_are_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context: Any = SimpleNamespace(
        client=_Client(), caller=SimpleNamespace(tenant="tenant:one")
    )
    with pytest.raises(OperationRefused) as plan:
        await access_service.explain_policy(context, {"plan": [{"a": 1}]}, None)
    assert (plan.value.code, plan.value.details["field"]) == (
        "INVALID_ARGUMENT",
        "plan",
    )
    monkeypatch.setattr(
        access_service, "_as_process", lambda *_: _Entered(context.client)
    )
    with pytest.raises(OperationRefused) as lease:
        await access_service.get_lease(context, {"lease_id": "x"}, None)
    assert lease.value.code == "NOT_FOUND"


class _Client:
    """The typed client: it validates a plan before it sends, and holds no lease."""

    def __init__(self) -> None:
        self.query = self.control_leases = self

    async def explain_policy(self, plan: list[dict[str, Any]]) -> Any:
        from medulla.generated import models

        models.MethodExplainPolicyParams.model_validate({"plan": {"ops": plan}})
        return {}

    async def get(self, **_: Any) -> None:
        return None


class _Entered:
    def __init__(self, client: Any) -> None:
        self._client = client

    async def __aenter__(self) -> Any:
        return self._client

    async def __aexit__(self, *_: Any) -> None:
        return None
