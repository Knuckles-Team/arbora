"""Which person a chat account belongs to (ARBORA-MESSAGING-R007.3).

A signed-in person asks for a code on arbora's page and sends it in a private chat. Then the
account of the chat acts for this person, until the person or an administrator ends the
link. The name, the telephone number and the text of a sender never link anything.

The engine keeps a code only as a digest, and a chat account as the digest of its platform
and its id. The account itself stands in the record of its link, because the person has to
recognise it.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from arbora.core.process_kv import ProcessKv

__all__ = [
    "CODE_TTL_S",
    "LINKS_NAMESPACE",
    "ChatAccount",
    "ChatLink",
    "ChatLinks",
    "LinkRefusal",
    "LinkRefused",
]

LINKS_NAMESPACE = "messaging.links"
#: A person copies the code from one window to another.
CODE_TTL_S = 600
#: So many wrong codes one account may send until the first of them is this old.
_TRIES, _TRIES_S = 5, 3600
#: No sign that looks like another one, because a person may type the code.
_SIGNS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_LENGTH = 12
_PAGE = 200


class LinkRefusal(StrEnum):
    """Why a code links nothing."""

    #: Nobody was given this code, or it was used, or it is too old.
    UNKNOWN_CODE = "unknown_code"
    TOO_MANY_TRIES = "too_many_tries"
    #: The account belongs to a person already, perhaps to this one.
    ALREADY_LINKED = "already_linked"


class LinkRefused(PermissionError):
    def __init__(self, reason: LinkRefusal) -> None:
        self.reason = reason
        super().__init__(reason.value)


@dataclass(frozen=True, slots=True)
class ChatAccount:
    """The sender of a message, as the platform names it."""

    platform: str
    user_id: str

    def key(self) -> str:
        return _digest(self.platform, self.user_id)


@dataclass(frozen=True, slots=True)
class ChatLink:
    """One chat account of one person."""

    link_id: str
    tenant: str
    principal: str
    platform: str
    user_id: str
    #: What the platform calls the account. It is shown to its person and decides nothing.
    user_name: str
    linked_at_ms: int


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _plain(code: str) -> str:
    """The code as it was made, however a person wrote it."""
    return "".join(sign for sign in code.upper() if sign.isalnum())


class ChatLinks:
    """The links and the open codes of one arbora."""

    def __init__(
        self, engine_of: Callable[[], Any], *, clock: Callable[[], float] = time.time
    ) -> None:
        self._records = ProcessKv(engine_of, LINKS_NAMESPACE)
        self._clock = clock

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    async def new_code(self, tenant: str, principal: str) -> tuple[str, int]:
        """A code for this person, and when it ends. An older one of the person ends now."""
        code = "".join(secrets.choice(_SIGNS) for _ in range(_LENGTH))
        ends_ms = self._now_ms() + CODE_TTL_S * 1000
        record = {"tenant": tenant, "principal": principal, "ends_ms": ends_ms}
        await self._clear_codes(tenant, principal)
        if not await self._records.cas(f"code:{_digest(code)}", 0, record):
            raise RuntimeError("the code was not kept")
        return f"{code[:4]}-{code[4:8]}-{code[8:]}", ends_ms

    async def _clear_codes(self, tenant: str, principal: str) -> None:
        """Remove the codes of this person and every code that is over."""
        now_ms = self._now_ms()
        async for key, code, version in self._records.under("code:", _PAGE):
            own = (code["tenant"], code["principal"]) == (tenant, principal)
            if own or code["ends_ms"] <= now_ms:
                await self._records.remove(key, version)

    async def redeem(
        self,
        account: ChatAccount,
        name: str,
        code: str,
        recorded: Callable[[ChatLink], AbstractAsyncContextManager[None]],
    ) -> ChatLink:
        """Link ``account`` to the person who was given ``code``.

        The code is used up before the link is written, so two accounts can not use one.
        ``recorded`` opens the entry of the audit first; without it no link is made.

        Raises:
            LinkRefused: the code opens nothing, or not for this account.
        """
        await self._require_tries_left(account)
        if await self.of(account) is not None:
            raise LinkRefused(LinkRefusal.ALREADY_LINKED)
        owner = await self._use(code)
        if owner is None:
            await self._note_wrong(account)
            raise LinkRefused(LinkRefusal.UNKNOWN_CODE)
        link = ChatLink(
            link_id=secrets.token_hex(16),
            tenant=owner["tenant"],
            principal=owner["principal"],
            platform=account.platform,
            user_id=account.user_id,
            user_name=name[:128],
            linked_at_ms=self._now_ms(),
        )
        async with recorded(link):
            await self._write(account, link)
        return link

    async def _write(self, account: ChatAccount, link: ChatLink) -> None:
        # The way from the id to the account comes first, so no link is without one.
        await self._records.cas(f"id:{link.link_id}", 0, {"account": account.key()})
        if not await self._records.cas(f"link:{account.key()}", 0, asdict(link)):
            await self._records.drop(f"id:{link.link_id}")
            raise LinkRefused(LinkRefusal.ALREADY_LINKED)

    async def stands(self, link_id: str) -> bool:
        return await self.named(link_id) is not None

    async def _use(self, code: str) -> Mapping[str, Any] | None:
        """Whose code this is; the one who gets the answer is the only one."""
        key = f"code:{_digest(_plain(code))}"
        found = await self._records.get(key)
        if found is None or not await self._records.taken(key, found[1]):
            return None
        return found[0] if found[0]["ends_ms"] > self._now_ms() else None

    async def _tries(self, account: ChatAccount) -> tuple[dict[str, Any], int]:
        found = await self._records.get(f"tries:{account.key()}")
        fresh = {"count": 0, "since_ms": self._now_ms()}
        if found is None:
            return fresh, 0
        old = found[0]["since_ms"] + _TRIES_S * 1000 <= self._now_ms()
        return (fresh if old else found[0]), found[1]

    async def _require_tries_left(self, account: ChatAccount) -> None:
        tries, _version = await self._tries(account)
        if tries["count"] >= _TRIES:
            raise LinkRefused(LinkRefusal.TOO_MANY_TRIES)

    async def _note_wrong(self, account: ChatAccount) -> None:
        """Count one wrong code. Two at once are two."""
        while True:
            tries, version = await self._tries(account)
            tries = {**tries, "count": tries["count"] + 1}
            if await self._records.cas(f"tries:{account.key()}", version, tries):
                return

    async def of(self, account: ChatAccount) -> ChatLink | None:
        """The link of this account now."""
        found = await self._records.get(f"link:{account.key()}")
        return None if found is None else ChatLink(**found[0])

    async def held_by(self, tenant: str) -> list[ChatLink]:
        found = [
            ChatLink(**record)
            async for _key, record, _version in self._records.under("link:", _PAGE)
        ]
        return [link for link in found if link.tenant == tenant]

    async def named(self, link_id: str) -> ChatLink | None:
        """The link with this id, while it stands."""
        found = await self._by_id(link_id)
        return None if found is None else ChatLink(**found[1])

    async def _by_id(self, link_id: str) -> tuple[str, dict[str, Any], int] | None:
        place = await self._records.get(f"id:{link_id}")
        if place is None:
            return None
        key = f"link:{place[0]['account']}"
        found = await self._records.get(key)
        if found is None or found[0]["link_id"] != link_id:
            return None
        return key, found[0], found[1]

    async def end(self, link_id: str) -> bool:
        """End this link; ``False`` when it had ended before."""
        found = await self._by_id(link_id)
        ended = found is not None and await self._records.taken(found[0], found[2])
        if ended:
            await self._records.drop(f"id:{link_id}")
        return ended
