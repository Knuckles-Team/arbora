"""What a chat says and does about the approval bypass (ARBORA-OPS-R918.29.7).

The words show the mode and end it. No word of a chat switches it on: the answer names
arbora's page, where the person signs in again. Only a sender who linked their account
counts, and only for their own mode.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Protocol

__all__ = ["ChatBypass", "bypass_reply", "is_bypass_word"]

logger = logging.getLogger(__name__)

#: The whole message; other words around it are a text for an agent.
_WORDS = re.compile(r"/?bypass(?:@\w+)?(?:\s+(on|off))?", re.IGNORECASE | re.ASCII)
_NOT_LINKED = "This chat account is not linked to a person of arbora."
_NOT_READ = "Arbora can not read or end the bypass now. End it at {page}"
_OFF = "The bypass is off. Arbora asks you again."
_IS_OFF = "The bypass is off. You can switch it on only at {page}"
_NOT_ALLOWED = "The bypass is off, and the host does not allow it to you."
_IS_ON = (
    "The bypass is on for {what} until {end}. Arbora approves in your place what you ask "
    "for. Write 'bypass off' to end it."
)
_ONLY_THERE = (
    "No message switches the bypass on. Sign in at {page} and switch it on there."
)


class ChatBypass(Protocol):
    """The mode of one linked person, as the host of the channel reads it."""

    @property
    def page(self) -> str:
        """The address where a person switches it on."""

    async def ends(self, principal: str) -> list[tuple[str, int]] | None:
        """Session and end of each switch; ``None`` when the host does not allow it."""

    async def off(self, principal: str) -> bool:
        """End everything of this person."""


def is_bypass_word(text: str) -> bool:
    return _WORDS.fullmatch(text.strip()) is not None


async def bypass_reply(
    principal: str, text: str, bypass: ChatBypass | None
) -> str | None:
    """The answer to one of the words, or ``None`` when the message is none of them.

    ``principal`` is the linked person, or empty where nobody signs in.
    """
    found = _WORDS.fullmatch(text.strip())
    if found is None:
        return None
    if not principal or bypass is None:
        return _NOT_LINKED
    word = (found[1] or "").lower()
    if word == "on":
        return _ONLY_THERE.format(page=bypass.page)
    try:
        return await (_ended if word == "off" else _shown)(principal, bypass)
    except Exception:
        logger.warning("a chat could not read or end the bypass", exc_info=True)
        return _NOT_READ.format(page=bypass.page)


async def _ended(principal: str, bypass: ChatBypass) -> str:
    done = await bypass.off(principal)
    return _OFF if done else _NOT_READ.format(page=bypass.page)


async def _shown(principal: str, bypass: ChatBypass) -> str:
    ends = await bypass.ends(principal)
    if ends is None:
        return _NOT_ALLOWED
    if not ends:
        return _IS_OFF.format(page=bypass.page)
    everywhere = [end for session, end in ends if not session]
    what = "all your sessions" if everywhere else _sessions(len(ends))
    last = max(everywhere or [end for _session, end in ends])
    return _IS_ON.format(what=what, end=_when(last))


def _sessions(count: int) -> str:
    return "one session" if count == 1 else f"{count} sessions"


def _when(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC")
