"""A chat shows and ends the bypass, and never switches it on (ARBORA-OPS-R918.29.7)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_switch import BypassSwitch
from arbora.mcp_server.chat_bypass import LinkedBypass
from arbora.messaging.host_ports import bind_host_ports
from tests.access.bypass_support import DAY, SwitchRows, allow, forbid, switch_in
from tests.messaging._fakes import FakeMessagingBackend
from tests.messaging.test_planner_handler import _event, _handler

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R918.29.7")]
TENANT, PAGE = "tenant:one", "https://arbora.example.test"


class _Directory:
    """The one link of the directory: the account at the provider is this person."""

    async def person_of(self, _tenant: str, subject: str, *, here: bool) -> str | None:
        return "person:ann" if subject == "principal-7" and not here else None


@pytest.fixture
def rows() -> SwitchRows:
    return SwitchRows()


@pytest.fixture
def switch(tmp_path: Path, rows: SwitchRows) -> Any:
    def now() -> int:
        return int(time.time() * 1000)

    allow(tmp_path, now() - 1, "person:ann", "person:bob", tenant=TENANT)
    found = switch_in(tmp_path, now, rows)
    directory: Any = _Directory()
    bind_host_ports(
        bypass=LinkedBypass(BypassApprovals(found, directory), directory, PAGE)
    )
    yield found
    forbid(tmp_path)


async def _on(switch: BypassSwitch, person: str, session: str = "") -> None:
    allowed = switch.allowed(TENANT, person)
    assert allowed is not None
    assert await switch.on(allowed, person, session, DAY)


async def _said(monkeypatch: Any, timer: Any, *texts: str, **more: Any) -> list[str]:
    handler, backend = (
        await _handler(monkeypatch, timer, **more),
        FakeMessagingBackend(),
    )
    for text in texts:
        await handler(_event(text), backend)
    await timer.advance(3.0)
    return [text for _channel, _message, text in backend.replies]


async def test_no_message_switches_the_mode_on(monkeypatch, timer, switch, rows):
    answers = await _said(
        monkeypatch, timer, "bypass on", "/bypass on", "/bypass@arbora_bot ON"
    )
    assert len(answers) == 3
    for answer in answers:
        assert f"{PAGE}/console/bypass" in answer and answer.startswith("No message")
    assert rows.rows == {} and await switch.standing(TENANT, "person:ann") == ()


async def test_a_linked_person_sees_and_ends_only_their_own(monkeypatch, timer, switch):
    await _on(switch, "person:ann")
    await _on(switch, "person:bob")
    shown, ended, after = await _said(
        monkeypatch, timer, "bypass", "Bypass off", "/bypass"
    )
    assert shown.startswith("The bypass is on for all your sessions until ")
    assert ended.startswith("The bypass is off.") and "The bypass is off." in after
    assert await switch.standing(TENANT, "person:ann") == ()
    assert len(await switch.standing(TENANT, "person:bob")) == 1


async def test_off_is_heard_while_a_loop_waits_for_an_answer(
    monkeypatch, timer, switch
):
    await _on(switch, "person:ann", "session-1")
    [shown] = await _said(monkeypatch, timer, "bypass", waiting=True)
    assert "for one session until" in shown
    await _said(monkeypatch, timer, "bypass off", waiting=True)
    assert await switch.standing(TENANT, "person:ann") == ()


@pytest.mark.parametrize(
    "text", ["please turn bypass off", "bypass offline", "bypass on now", "no bypass"]
)
async def test_other_words_are_no_command(monkeypatch, timer, switch, text):
    await _on(switch, "person:ann")
    [answer] = await _said(monkeypatch, timer, text)
    assert "does not start an agent" in answer
    assert len(await switch.standing(TENANT, "person:ann")) == 1


async def test_a_sender_without_a_link_learns_and_ends_nothing(
    monkeypatch, timer, switch
):
    await _on(switch, "person:ann")
    handler, backend = await _handler(monkeypatch, timer), FakeMessagingBackend()
    monkeypatch.setenv("MESSAGING_SENDER_PRINCIPALS", "{}")
    for text in ("bypass", "bypass off"):
        await handler(_event(text), backend)
    assert {text for *_where, text in backend.replies} == {
        "This chat account is not linked to a person of arbora."
    }
    assert len(await switch.standing(TENANT, "person:ann")) == 1


async def test_what_can_not_be_ended_is_said(monkeypatch, timer, switch, rows):
    await _on(switch, "person:ann")
    rows.broken = True
    [answer] = await _said(monkeypatch, timer, "bypass off")
    assert "can not read or end the bypass now" in answer
