"""A chat account acts only for the person who linked it (ARBORA-MESSAGING-R007.3)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import pytest

from arbora.messaging.chat_links import (
    CODE_TTL_S,
    ChatAccount,
    ChatLink,
    ChatLinks,
    LinkRefusal,
    LinkRefused,
)

from ._chats import ANN, BEN, TENANT, Door, Rows, message, serving

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-MESSAGING-R007.3")]
PHONE, OTHER = ChatAccount("telegram", "7"), ChatAccount("telegram", "8")


class _Clock:
    now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@asynccontextmanager
async def _recorded(_link: ChatLink) -> Any:
    yield


async def _why(links: ChatLinks, account: ChatAccount, code: str) -> LinkRefusal:
    with pytest.raises(LinkRefused) as refused:
        await links.redeem(account, "", code, _recorded)
    return refused.value.reason


async def test_a_code_links_one_account_to_one_person_once() -> None:
    rows = Rows()
    links = ChatLinks(lambda: rows)
    code, _ends = await links.new_code(TENANT, ANN)
    assert code not in rows.text() and code.replace("-", "") not in rows.text()
    # Two accounts send the same code at once, each as a person types it.
    both = await asyncio.gather(
        links.redeem(PHONE, "Ada", code.lower().replace("-", " "), _recorded),
        links.redeem(OTHER, "Eve", code, _recorded),
        return_exceptions=True,
    )
    [link] = [one for one in both if isinstance(one, ChatLink)]
    assert (link.tenant, link.principal) == (TENANT, ANN)
    assert [one.reason for one in both if isinstance(one, LinkRefused)] == [
        LinkRefusal.UNKNOWN_CODE
    ]
    assert await links.held_by(TENANT) == [link] and await links.held_by("x") == []
    # The account of one person takes no second one before its link has ended.
    mine = ChatAccount(link.platform, link.user_id)
    second, _ends = await links.new_code(TENANT, BEN)
    assert await _why(links, mine, second) is LinkRefusal.ALREADY_LINKED
    assert await links.end(link.link_id) and not await links.end(link.link_id)
    assert await links.of(mine) is None and not await links.stands(link.link_id)
    assert (await links.redeem(mine, "Ada", second, _recorded)).principal == BEN


async def test_an_old_and_a_replaced_code_link_nothing() -> None:
    rows, clock = Rows(), _Clock()
    links = ChatLinks(lambda: rows, clock=clock)
    first, _ends = await links.new_code(TENANT, ANN)
    second, _ends = await links.new_code(TENANT, ANN)
    assert await _why(links, PHONE, first) is LinkRefusal.UNKNOWN_CODE
    clock.now += CODE_TTL_S
    assert await _why(links, PHONE, second) is LinkRefusal.UNKNOWN_CODE


async def test_who_guesses_is_stopped_for_a_time() -> None:
    rows, clock = Rows(), _Clock()
    links = ChatLinks(lambda: rows, clock=clock)
    reasons = [await _why(links, PHONE, f"GUESS{n}") for n in range(6)]
    assert reasons == [LinkRefusal.UNKNOWN_CODE] * 5 + [LinkRefusal.TOO_MANY_TRIES]
    code, _ends = await links.new_code(TENANT, ANN)
    assert await _why(links, PHONE, code) is LinkRefusal.TOO_MANY_TRIES
    # Another account is not held up by it.
    assert (await links.redeem(OTHER, "", code, _recorded)).principal == ANN
    clock.now += 3601
    code, _ends = await links.new_code(TENANT, ANN)
    assert (await links.redeem(PHONE, "", code, _recorded)).principal == ANN


async def test_without_an_entry_in_the_audit_no_link_is_made() -> None:
    rows = Rows()
    links = ChatLinks(lambda: rows)

    @asynccontextmanager
    async def refused(_link: ChatLink) -> Any:
        raise ConnectionError("no audit")
        yield

    code, _ends = await links.new_code(TENANT, ANN)
    with pytest.raises(ConnectionError):
        await links.redeem(PHONE, "", code, refused)
    assert await links.of(PHONE) is None
    assert await _why(links, PHONE, code) is LinkRefusal.UNKNOWN_CODE


async def test_the_message_with_the_code_is_not_stored() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    code, _ends = await chats.links.new_code(TENANT, ANN)
    assert await chats.take(message(f"/link {code}"), "Ada")
    assert code not in rows.text()
    await chats.idle()
    assert [link.principal for link in door.audited] == [ANN]
    assert "is connected" in chats.sent[0][1]
    # The same message again answers nothing and uses no other code.
    assert await chats.take(message(f"/link {code}"))
    assert len(chats.sent) == 1 and door.calls == []
