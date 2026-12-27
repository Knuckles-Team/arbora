"""A chat shows and ends the bypass, and never switches it on (ARBORA-OPS-R918.29.7)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_switch import BypassSwitch
from arbora.mcp_server.chat_bypass import LinkedBypass
from arbora.messaging.bypass_words import bypass_reply
from tests.access.bypass_support import DAY, SwitchRows, allow, forbid, switch_in

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R918.29.7")]
TENANT, PAGE = "tenant:one", "https://arbora.example.test"


@pytest.fixture
def rows() -> SwitchRows:
    return SwitchRows()


@pytest.fixture
def switch(tmp_path: Path, rows: SwitchRows) -> Any:
    def now() -> int:
        return int(time.time() * 1000)

    allow(tmp_path, now() - 1, "person:ann", "person:bob", tenant=TENANT)
    found = switch_in(tmp_path, now, rows)
    yield found
    forbid(tmp_path)


async def _on(switch: BypassSwitch, person: str, session: str = "") -> None:
    allowed = switch.allowed(TENANT, person)
    assert allowed is not None
    assert await switch.on(allowed, person, session, DAY)


async def _said(switch: BypassSwitch, *texts: str, person: str = "person:ann") -> Any:
    directory: Any = None
    bypass = LinkedBypass(BypassApprovals(switch, directory), PAGE)
    return [await bypass_reply(person, text, bypass) for text in texts]


async def test_no_message_switches_the_mode_on(switch, rows):
    answers = await _said(switch, "bypass on", "/bypass on", "/bypass@arbora_bot ON")
    assert len(answers) == 3
    for answer in answers:
        assert f"{PAGE}/console/bypass" in answer and answer.startswith("No message")
    assert rows.rows == {} and await switch.standing(TENANT, "person:ann") == ()


async def test_a_linked_person_sees_and_ends_only_their_own(switch):
    await _on(switch, "person:ann")
    await _on(switch, "person:bob")
    shown, ended, after = await _said(switch, "bypass", "Bypass off", "/bypass")
    assert shown.startswith("The bypass is on for all your sessions until ")
    assert ended.startswith("The bypass is off.") and "The bypass is off." in after
    assert await switch.standing(TENANT, "person:ann") == ()
    assert len(await switch.standing(TENANT, "person:bob")) == 1


async def test_off_ends_a_bypass_for_one_session(switch):
    await _on(switch, "person:ann", "session-1")
    [shown] = await _said(switch, "bypass")
    assert "for one session until" in shown
    await _said(switch, "bypass off")
    assert await switch.standing(TENANT, "person:ann") == ()


@pytest.mark.parametrize(
    "text", ["please turn bypass off", "bypass offline", "bypass on now", "no bypass"]
)
async def test_other_words_are_no_command(switch, text):
    await _on(switch, "person:ann")
    [answer] = await _said(switch, text)
    assert answer is None
    assert len(await switch.standing(TENANT, "person:ann")) == 1


async def test_without_a_person_a_chat_learns_and_ends_nothing(switch):
    await _on(switch, "person:ann")
    answers = await _said(switch, "bypass", "bypass off", person="")
    assert set(answers) == {"This chat account is not linked to a person of arbora."}
    # Somebody the host does not allow the mode learns only that.
    [shown] = await _said(switch, "bypass", person="person:eve")
    assert "does not allow it to you" in shown
    assert len(await switch.standing(TENANT, "person:ann")) == 1


async def test_what_can_not_be_ended_is_said(switch, rows):
    await _on(switch, "person:ann")
    rows.broken = True
    [answer] = await _said(switch, "bypass off")
    assert "can not read or end the bypass now" in answer
