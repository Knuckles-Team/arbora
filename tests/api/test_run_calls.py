"""A person reads what their own run called, asked and did by a bypass."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.agent_runs import record_run_event
from arbora.api.errors import EngineRefusal, FleetRefusal, to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.run_calls import handle_runs_calls, operations
from arbora.core.bypass_answers import CallAnswers
from arbora.core.call_ending import CallEnding, ending_of
from arbora.core.settings import RuntimeConfig
from arbora.fleet.unsent import Why, unsent
from arbora.mcp_server.run_reader import NativeRunReader
from arbora.mcp_server.runtime import _emit_native_intent_event
from arbora.run_origin import RunOriginRegistry
from arbora.security.operation_result import OpError
from tests.api.test_run_replay import reader_context

pytestmark = [pytest.mark.spec("ARBORA-OPS-R916.2"), pytest.mark.asyncio]
RUN = "run-one"


class _Records:
    """The kept records of one run, as the engine returns them."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def create_run_record(self, _id: str, _kind: str, row: dict[str, Any]) -> None:
        self.rows.append(row)

    def query_run_records(
        self, where: str, returning: str, params: Any, submitter: Any = None
    ) -> list[dict[str, Any]]:
        assert "tool_call" in where and "ORDER BY e.at_ms" in returning
        rows = [r for r in self.rows if r["run_id"] == params["run_id"]]
        return sorted(rows, key=lambda row: row["at_ms"])[: params["limit"]]


def _call(records: _Records, tool: str, payload: Any, *bypass_of: str) -> None:
    params = {"server": "shop", "tool": tool, "arguments": {"card": "4111"}}
    _emit_native_intent_event(
        "act",
        RUN,
        {"op": "fleet.call", "params": params},
        payload,
        lambda event: record_run_event(event, engine_provider=lambda: records),
        CallAnswers(list(bypass_of)),
    )


def _refused(code: str, **details: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "details": details}}


@pytest.fixture
def records() -> _Records:
    kept = _Records()
    _call(kept, "look", {"ok": True, "result": "secret answer"})
    _call(kept, "change", _refused("APPROVAL_REQUIRED", approval_id="ask-1"))
    _call(kept, "change", {"ok": True}, "person:owner")
    _call(kept, "pay", _refused("POLICY_DENIED"))
    return kept


async def _read(
    records: _Records, monkeypatch: pytest.MonkeyPatch, owned: bool = True, **more: Any
) -> Any:
    reader = NativeRunReader(
        lambda: records, origins=RunOriginRegistry(), config=RuntimeConfig()
    )
    item = {"status": "succeeded"} if owned else None
    monkeypatch.setattr(reader._authority, "_authorized_item", lambda *_args: item)
    context = replace(reader_context(), services={"run_trace_reader": reader})
    [op] = operations()
    return await handle_runs_calls(context, {"run_id": RUN, **more}, op)


async def test_a_person_reads_what_their_run_called_and_who_was_asked(
    records: _Records, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = await _read(records, monkeypatch)
    facts = [
        (c["tool"], c["outcome"], c["error_code"], c["approval_id"], c["bypass_of"])
        for c in read["calls"]
    ]
    assert facts == [
        ("look", "ok", None, None, None),
        ("change", "asked", "APPROVAL_REQUIRED", "ask-1", None),
        ("change", "ok", None, None, "person:owner"),
        ("pay", "refused", "POLICY_DENIED", None, None),
    ]
    assert all(call["at_ms"] > 0 for call in read["calls"])
    shown = json.dumps(read)
    assert "4111" not in shown and "secret answer" not in shown


async def test_the_calls_come_in_parts(
    records: _Records, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _read(records, monkeypatch, limit=3)
    rest = await _read(records, monkeypatch, offset=3, limit=3)
    assert (len(first["calls"]), first["has_more"]) == (3, True)
    assert ([c["tool"] for c in rest["calls"]], rest["has_more"]) == (["pay"], False)


async def test_the_run_of_somebody_else_is_not_there(
    records: _Records, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(OperationRefused) as refused:
        await _read(records, monkeypatch, owned=False)
    assert refused.value.code == "RUN_NOT_FOUND"


async def test_without_a_reader_the_operation_is_unavailable() -> None:
    [op] = operations()
    with pytest.raises(OperationRefused) as refused:
        await handle_runs_calls(SimpleNamespace(services={}), {"run_id": RUN}, op)
    assert refused.value.code == "UNAVAILABLE"


def _from(source: str, code: str, **details: Any) -> dict[str, Any]:
    error: Exception | OpError = OpError(code, details)
    if source == "fleet":
        error = FleetRefusal(code, "shop", "change", told=details)
    if source == "engine":
        error = EngineRefusal(code)
    _status, envelope = to_envelope(
        error, op="fleet.call", request_id="r", registry_digest="d"
    )
    return envelope


def _plan(**facts: Any) -> dict[str, Any]:
    return {"ok": True, "result": None, "meta": {"plan": {"plan_ref": "p", **facts}}}


def _said(code: str, **details: Any) -> dict[str, Any]:
    return dict(_refused(code, **details)["error"])


ENDINGS = {
    "done": ({"ok": True, "result": 1}, "ok", None),
    "a question as the answer": (_plan(approval_id="ask-1"), "asked", "ask-1"),
    "a plan": (_plan(), "planned", None),
    "a limit": (
        _from("arbora", "RUN_LIMIT_EXCEEDED", field="x"),
        "beyond_limits",
        None,
    ),
    "a person said no": (_from("arbora", "APPROVAL_DENIED"), "denied", None),
    "a rule": (_from("arbora", "POLICY_DENIED"), "refused", None),
    "not opened": (
        _from("arbora", "UNAVAILABLE", **unsent("x", Why.NOT_OPENED).told()),
        "not_sent",
        None,
    ),
    "no entry": (
        _from("fleet", "UNAVAILABLE", **unsent("x", Why.NOT_CONFIGURED).told()),
        "not_sent",
        None,
    ),
    "a lost answer": (_from("arbora", "INDETERMINATE"), "unknown", None),
    "a read that is not repeated": (
        _from("arbora", "UNAVAILABLE", **unsent("x", Why.NOT_REPEATED).told()),
        "unknown",
        None,
    ),
    "the connector says no": (_from("fleet", "CHILD_REFUSED"), "failed", None),
    "the engine says no": (_from("engine", "NOT_FOUND"), "failed", None),
    "no answer at all": ("text", "unknown", None),
    "a no that names its question": (
        _refused("APPROVAL_DENIED", approval_id="ask-1"),
        "denied",
        None,
    ),
    "an ended question": (
        _refused("PLAN_EXPIRED", approval_id="ask-1"),
        "refused",
        None,
    ),
    "a connector that names a question": (
        {"error": {**_said("APPROVAL_REQUIRED", approval_id="x"), "source": "fleet"}},
        "failed",
        None,
    ),
    "done, and the answer is kept back": (
        _from("arbora", "CONTENT_QUARANTINED", effect_applied=True),
        "withheld",
        None,
    ),
    "done, and a hook refused its answer": (
        _refused("POLICY_DENIED", effect_applied=True),
        "withheld",
        None,
    ),
    "done, and its record is lost": (
        _from("arbora", "INDETERMINATE", effect_applied=True),
        "withheld",
        None,
    ),
}


@pytest.mark.parametrize("end", ENDINGS)
async def test_only_a_call_that_was_done_is_ok(
    end: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer, outcome, question = ENDINGS[end]
    kept = _Records()
    _call(kept, "change", answer)
    [call] = (await _read(kept, monkeypatch))["calls"]
    assert (call["outcome"], call["approval_id"]) == (outcome, question)
    assert kept.rows[0]["ok"] is (outcome == "ok")


async def test_each_reason_of_a_stopped_call_has_an_end() -> None:
    """A new reason without an entry would read as a failure of the connector."""
    for why in Why:
        answer = _from("fleet", "UNAVAILABLE", **unsent("x", why).told())
        assert ending_of(answer)[0] in {CallEnding.NOT_SENT, CallEnding.UNKNOWN}, why


@pytest.mark.spec("ARBORA-A2A-R001.2.2.6")
async def test_the_record_names_who_said_yes_to_a_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept = _Records()
    _emit_native_intent_event(
        "act",
        RUN,
        {"op": "schedules.create", "plan_ref": "arbora_plan:1"},
        {"ok": True},
        lambda event: record_run_event(event, engine_provider=lambda: kept),
        CallAnswers(approved=["person:ed"]),
    )
    [call] = (await _read(kept, monkeypatch))["calls"]
    assert (call["approved_by"], call["bypass_of"]) == ("person:ed", None)
    assert call["answers"] == "action_approval:1"
