"""People run agents under their own accounts on the real engine (ARBORA-OPS-R021.4.5.1.2.1).

Each case goes through the A2A door with the person's own token. The engine records who
submitted the run, and arbora's process works on it.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from tests._boot_model import REPLY, SLOW_REPLY_TRIGGER
from tests.access.test_approval_decision_real_engine import Runtime
from tests.test_agents_start_real_engine import (
    _given,
    _headers,
    _message,
    _rpc,
)
from tests.test_real_boot import (
    PROCESS_SUBJECT,
    TENANT_GRAPH,
    _booted_stack,
    _person_id,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1"),
]

#: What a person's token carries for agent work, and no more.
EVERYDAY = ("kg:read", "kg:write", "mcp:discover", "mcp:delegate")


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _booted_stack(signer_grants=("tenant:boot",)) as booted:
        yield booted
        print(booted["logs"]())


def _token(stack: dict[str, Any], who: str) -> str:
    """A fresh sign-in of a person who holds everyday rights only."""
    return str(stack["mint"](who, roles=EVERYDAY, session_ref=uuid.uuid4().hex))


def _ask(stack: dict[str, Any], who: str, text: str) -> Any:
    message = {"message": _message(text, {})}
    return _rpc(stack, "message/stream", message, _token(stack, who))


def _task_ids(answer: Any) -> set[str]:
    frames = [
        json.loads(line.removeprefix("data: "))
        for line in answer.text.splitlines()
        if line.startswith("data: ")
    ]
    results = [frame.get("result") or {} for frame in frames]
    return {str(r["taskId"]) for r in results if r.get("taskId")}


def test_two_people_get_answers_and_each_sees_only_their_own_run(
    stack: dict[str, Any],
) -> None:
    tasks: dict[str, str] = {}
    for who in ("ada", "bea"):
        text = f"{who} {uuid.uuid4().hex}"
        began = time.monotonic()
        answer = _ask(stack, who, text)
        print(who, f"{time.monotonic() - began:.1f}s", answer.text[-1500:])
        assert answer.status_code == 200, answer.text
        assert REPLY in answer.text and '"completed"' in answer.text
        assert _given(stack, text), "the model was not called"
        [tasks[who]] = _task_ids(answer)
    for who in tasks:
        for owner, task in tasks.items():
            read = _rpc(stack, "tasks/get", {"id": task}, _token(stack, who)).json()
            assert ("result" in read) is (who == owner), read


def _run_of(task: dict[str, Any]) -> str:
    """The id of the run that works on ``task``."""
    return str(task["metadata"]["arbora"]["runId"])


def _read(stack: dict[str, Any], who: str, task: str) -> dict[str, Any]:
    return dict(_rpc(stack, "tasks/get", {"id": task}, _token(stack, who)).json())


def _as_person(
    stack: dict[str, Any], who: str, op_id: str, params: dict[str, Any]
) -> dict[str, Any]:
    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    headers = _headers(_token(stack, who))
    return dict(httpx.post(url, json=params, headers=headers, timeout=120).json())


def _write_as_person(
    stack: dict[str, Any], who: str, op_id: str, params: dict[str, Any]
) -> dict[str, Any]:
    """A write that is previewed first and then done."""
    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    # An editor of the graph; the everyday rights alone write no node.
    editor = (*EVERYDAY, "node:write")
    headers = _headers(stack["mint"](who, roles=editor, session_ref=uuid.uuid4().hex))
    planned = {**params, "require_plan": True}
    bearer = {"Authorization": headers["Authorization"]}
    preview = httpx.post(url, json=planned, headers=bearer, timeout=120).json()
    plan = preview["error"]["details"]["plan_ref"]
    keyed = {**headers, "Arbora-Plan-Ref": plan}
    return dict(httpx.post(url, json=planned, headers=keyed, timeout=120).json())


def test_the_answer_and_the_history_of_a_run_stay_with_its_person(
    stack: dict[str, Any],
) -> None:
    [task] = _task_ids(_ask(stack, "ada", f"history {uuid.uuid4().hex}"))
    read = _read(stack, "ada", task)
    print("read", json.dumps(read)[-1500:])
    assert REPLY in json.dumps(read["result"]["artifacts"])
    params = {"task_id": task, "run_id": _run_of(read["result"])}
    events = _as_person(stack, "ada", "runs.events", params)
    print("events", json.dumps(events)[-1500:])
    page = events["result"]["value"]
    assert page["availability"] == "available" and page["terminal"] is True
    assert page["events"][-1]["type"] == "graph_complete"
    foreign = _as_person(stack, "bea", "runs.events", params)
    assert foreign["result"]["value"]["availability"] == "unavailable"


def _record(who: str, run: str, sequence: int, text: str) -> dict[str, Any]:
    """A row that looks like the last event of a run of ``who``."""
    payload = {
        "type": "graph_complete",
        "run_id": run,
        "event_id": f"forged-{sequence}",
        "sequence": sequence,
        "result": {"output": text},
    }
    return {
        "type": "RunEvent",
        "node_type": "RunEvent",
        "run_id": run,
        "task_id": run,
        "event_type": "graph_complete",
        "event_id": payload["event_id"],
        "sequence": sequence,
        "step": 0,
        "payload": json.dumps(payload, sort_keys=True),
        "principal": who,
        "tenant": "boot",
    }


def test_a_record_that_a_person_writes_changes_no_answer(
    stack: dict[str, Any],
) -> None:
    """Neither for the own run nor for the run of somebody else."""
    import msgpack

    [task] = _task_ids(_ask(stack, "ada", f"forged {uuid.uuid4().hex}"))
    before = _read(stack, "ada", task)
    events = _as_person(stack, "ada", "runs.events", {"run_id": task})
    for writer in ("ada", "bea"):
        row = _record("ada", task, 1, f"FORGED by {writer}")
        written = _write_as_person(
            stack,
            writer,
            "eg.graph.CreateNodeIfAbsent",
            {
                "node_id": f"runevent:{task}:{writer}",
                "properties_msgpack": list(msgpack.packb(row, use_bin_type=True)),
            },
        )
        print("forged", writer, json.dumps(written)[-600:])
        assert written["ok"] is True, written
    after = _read(stack, "ada", task)
    assert "FORGED" not in json.dumps(after)
    assert after["result"]["artifacts"] == before["result"]["artifacts"]
    again = _as_person(stack, "ada", "runs.events", {"run_id": task})
    assert again["result"]["value"] == events["result"]["value"]


def _until_asked(stack: dict[str, Any], text: str) -> None:
    ends = time.monotonic() + 40
    while not _given(stack, text):
        assert time.monotonic() < ends, "the model was not called"
        time.sleep(0.2)


def test_a_person_stops_their_working_run_and_nobody_else_can(
    stack: dict[str, Any],
) -> None:
    text = f"{SLOW_REPLY_TRIGGER} {uuid.uuid4().hex}"
    with ThreadPoolExecutor(1) as other:
        streamed = other.submit(_ask, stack, "ada", text)
        _until_asked(stack, text)
        listed = _rpc(stack, "tasks/list", {}, _token(stack, "ada")).json()
        [task] = [
            t["id"]
            for t in listed["result"]["tasks"]
            if t["status"]["state"] == "working"
        ]
        cancel = ("tasks/cancel", {"id": task})
        refused = _rpc(stack, *cancel, _token(stack, "bea")).json()
        assert "error" in refused, refused
        assert _read(stack, "ada", task)["result"]["status"]["state"] == "working"
        began = time.monotonic()
        done = _rpc(stack, *cancel, _token(stack, "ada")).json()
        print("cancel", f"{time.monotonic() - began:.1f}s", json.dumps(done)[-1500:])
        assert done["result"]["status"]["state"] == "canceled"
        answer = streamed.result(timeout=30)
    assert '"canceled"' in answer.text and REPLY not in answer.text
    assert _read(stack, "ada", task)["result"]["status"]["state"] == "canceled"


def _state(stack: dict[str, Any], who: str, task: str) -> str:
    return str(_read(stack, who, task)["result"]["status"]["state"])


def _lead(stack: dict[str, Any], who: str, op_id: str, params: dict[str, Any]) -> Any:
    answer = _as_person(stack, who, op_id, params)
    print(op_id, who, json.dumps(answer)[-900:])
    return answer


@pytest.mark.spec("ARBORA-A2A-R001.6")
def test_a_person_starts_a_run_and_leads_it_while_it_works(
    stack: dict[str, Any],
) -> None:
    """`agents.run` answers at once; every other step reaches the run by its id."""
    text = f"{SLOW_REPLY_TRIGGER} {uuid.uuid4().hex}"
    asked = {"message": _message(text, {}), "blocking": False}
    began = time.monotonic()
    started = _lead(stack, "ada", "agents.run", asked)["result"]["value"]
    assert time.monotonic() - began < 20, "the start waited for the answer"
    named, run = {"task_id": started["id"]}, {"run_id": _run_of(started)}
    _until_asked(stack, text)
    read = _lead(stack, "ada", "agents.tasks.get", named)["result"]["value"]
    assert (read["task_id"], read["state"]) == (started["id"], "active")
    listed = _lead(stack, "ada", "agents.tasks.list", {})["result"]["value"]
    assert started["id"] in {task["task_id"] for task in listed["items"]}
    for step, state in (("pause", "paused"), ("resume", "running")):
        told = _write_as_person(stack, "ada", f"agents.tasks.{step}", run)
        told = told["result"]["value"]
        assert told["state"] == state
    for call, op_id, params in (
        (_lead, "get", named),
        (_write_as_person, "pause", run),
        (_lead, "cancel", named),
    ):
        refused = call(stack, "bea", f"agents.tasks.{op_id}", params)
        assert refused["error"]["code"] == "NOT_FOUND"
    done = _lead(stack, "ada", "agents.tasks.cancel", named)["result"]["value"]
    assert done["status"]["state"] == "canceled"


@pytest.mark.spec("ARBORA-A2A-R001.8")
def test_a_call_that_waits_is_answered_before_its_line_ends(
    stack: dict[str, Any],
) -> None:
    text = f"{SLOW_REPLY_TRIGGER} {uuid.uuid4().hex}"
    began = time.monotonic()
    answer = _lead(stack, "ada", "agents.run", {"message": _message(text, {})})
    task, waited = answer["result"]["value"], time.monotonic() - began
    assert 20 < waited < 45, waited
    assert task["status"]["state"] == "working"
    assert "agents.tasks.get" in task["metadata"]["arbora"]["nextStep"]
    ends = time.monotonic() + 90
    while (state := _state(stack, "ada", task["id"])) == "working":
        assert time.monotonic() < ends, "the run did not go on to its end"
        time.sleep(2)
    assert state == "completed"


def test_a_person_has_answers_after_a_restart(stack: dict[str, Any]) -> None:
    stack["restart_arbora"]()
    answer = _ask(stack, "ada", f"again {uuid.uuid4().hex}")
    assert REPLY in answer.text, answer.text[-1500:]


async def _disable(stack: dict[str, Any], person: str) -> None:
    """What the host's command does; the page would ask for a new sign-in."""
    from arbora.identity.engine_admin import EngineIdentityAdmin

    runtime, admin = Runtime(stack), EngineIdentityAdmin(graph=TENANT_GRAPH)
    claims = runtime.claims(PROCESS_SUBJECT, ["identity:admin"])
    status = {"principal_id": person, "status": "disabled"}
    async with runtime.as_principal(PROCESS_SUBJECT, "identity:admin") as client:
        await admin.identity(
            client, claims, "user", "set_status", status, expect="done"
        )


def test_a_disabled_person_gets_no_run_and_is_told_why(stack: dict[str, Any]) -> None:
    first = f"before {uuid.uuid4().hex}"
    assert REPLY in _ask(stack, "cleo", first).text
    asyncio.run(_disable(stack, _person_id(stack, "cleo")))
    text = f"after {uuid.uuid4().hex}"
    began = time.monotonic()
    answer = _ask(stack, "cleo", text)
    print("disabled", answer.status_code, answer.text[-1500:])
    assert time.monotonic() - began < 30, "a refusal does not hang"
    assert '"completed"' not in answer.text and REPLY not in answer.text
    assert _given(stack, text) == []
