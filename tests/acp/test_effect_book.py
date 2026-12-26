"""Each effect in the folder of a person is on record, or does not happen (ARBORA-ACP-R001.11.8)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from meristem.host_ports import ClientCapabilityRefused

from arbora.acp.client_transport import ClientTransport
from arbora.acp.effect_book import EffectBook, engine_keep, states_of
from arbora.run_records import RUN_RECORD_KINDS
from tests.acp.test_client_effects import CREATE, WRITE, write
from tests.acp.test_client_folder import Files, opened

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.8")


class Records:
    """An engine that keeps the records of a run, until it can not."""

    def __init__(self) -> None:
        self.kept: list[dict[str, Any]] = []
        self.room = 99

    def create_run_record(self, node_id: str, label: str, body: dict[str, Any]) -> None:
        assert label == "RunEvent" and body["event_type"] in RUN_RECORD_KINDS
        if len(self.kept) >= self.room:
            raise RuntimeError("the engine is not there")
        self.kept.append(body)

    @property
    def said(self) -> list[dict[str, Any]]:
        return [json.loads(body["payload"]) for body in self.kept]

    @property
    def states(self) -> list[str]:
        return [one["state"] for one in states_of(b["payload"] for b in self.kept)]


async def working(person: Any, records: Records, **more: Any) -> Any:
    session = await opened(person, "/work")
    book = EffectBook(engine_keep(lambda: records), person="ann", session=session.id)
    book.run_id = "run-1"
    session.to = ClientTransport(session.agent, session.id, book=book, **more)
    return session


async def test_the_record_names_each_effect_without_its_content():
    records, person = Records(), Files("allow_always", "allow_once", "reject")
    session = await working(person, records)
    await session.to.call(WRITE, write("a.py", "the new text"))
    await session.to.call(WRITE, write("b.py", "the new text"))
    started = await session.to.call(
        CREATE, {"command": "rm", "args": ["-r", "leftovers"]}
    )
    of = {"terminalId": json.loads(started)["terminalId"]}
    assert records.states == ["happened", "happened", "unknown"]
    await session.to.call("terminal/wait_for_exit", of)
    await session.to.call("terminal/kill", of)
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        await session.to.call(CREATE, {"command": "make"})
    assert [(e["kind"], e["decision"], e["result"]) for e in records.said] == [
        ("write", "once", "begun"),
        ("write", "once", "done"),
        ("write", "session", "begun"),
        ("write", "session", "done"),
        ("command", "once", "begun"),
        ("command", "once", "done"),
        ("command", "refused", "refused"),
    ]
    assert records.states == ["happened"] * 3 + ["did not happen"]
    first, deletes = records.said[0], records.said[4]
    assert (first["person"], first["session"]) == ("ann", session.id)
    assert first["folder"] == "/work" and first["digest"].startswith("sha256:")
    assert first["at_ms"] > 0 and deletes["dangers"] == ["deletes files"]
    text = json.dumps(records.kept)
    for content in ("the new text", "leftovers", "a.py", "make", "hello"):
        assert content not in text


async def test_an_effect_without_a_record_does_not_start():
    records, person = Records(), Files("allow_once", "allow_once")
    records.room = 0
    session = await working(person, records)
    for method, params in (WRITE, write("a.py")), (CREATE, {"command": "ls"}):
        with pytest.raises(ClientCapabilityRefused, match="not_recorded"):
            await session.to.call(method, params)
    assert person.done == []


async def test_an_end_without_a_record_is_told_by_name():
    records, person = Records(), Files("allow_once")
    records.room = 1
    session = await working(person, records)
    assert await session.to.call(WRITE, write("a.py")) == "written"
    [card] = person.updates
    assert card.title.startswith("Done, but not recorded: write ")
    assert card.status == "failed" and records.states == ["unknown"]


@pytest.mark.spec("ARBORA-ACP-R001.11.3")
async def test_a_yes_that_comes_after_the_stop_does_nothing():
    records = Records()
    stopped: list[bool] = []

    class Ended(Exception):
        pass

    async def gate() -> None:
        if stopped:
            raise Ended

    class Late(Files):
        async def request_permission(self, **asked: Any) -> Any:
            stopped.append(True)
            return await super().request_permission(**asked)

    for method, params in (WRITE, write("a.py")), (CREATE, {"command": "ls"}):
        stopped.clear()
        person = Late("allow_once")
        session = await working(person, records, gate=gate)
        with pytest.raises(Ended):
            await session.to.call(method, params)
        assert person.done == [] and len(person.questions) == 1
    assert records.kept == []


@pytest.mark.spec("ARBORA-ACP-R001.11.3")
async def test_a_stop_between_the_yes_and_the_step_does_nothing():
    """The harness asks first and sends later; the stop can come between the two."""
    stopped: list[bool] = []

    async def gate() -> None:
        if stopped:
            raise RuntimeError("stopped")

    person = Files("allow_once")
    session = await working(person, Records(), gate=gate)
    await session.to.permit(WRITE, write("a.py"))
    stopped.append(True)
    with pytest.raises(RuntimeError, match="stopped"):
        await session.to.call(WRITE, write("a.py"))
    assert person.done == []


@pytest.mark.spec("ARBORA-ACP-R001.11.3")
async def test_a_call_that_names_another_command_than_the_one_shown_is_asked_again():
    records, person = Records(), Files("allow_once", "reject", "reject")
    session = await working(person, records)
    await session.to.permit(CREATE, {"command": "ls"})
    for other in ({"command": "rm -rf x"}, {"command": "ls", "args": ["-la"]}):
        with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
            await session.to.call(CREATE, other)
    shown = [asked[0].raw_input for asked in person.questions]
    assert [one["command"] for one in shown] == ["ls", "rm -rf x", "ls"]
    assert person.done == [] and records.states == ["did not happen"] * 2


async def test_a_command_that_nobody_can_show_is_refused():
    person = Files("allow_once")
    session = await working(person, Records())
    for odd in ({}, {"command": 7}, {"command": "ls", "args": [["a"]]}):
        with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
            await session.to.call(CREATE, odd)
    assert person.questions == [] and person.done == []
