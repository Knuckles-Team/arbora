"""The bypass in one coding session (ARBORA-OPS-R918.29.4, R918.29.5).

Nothing is decided here: each step asks arbora's one judgement anew, with what this
session knows. That is above all whether a file with secrets was read in it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from arbora.access.bypass_judgement import Act

from .dangers import READS_SECRETS
from .effects import Effect

__all__ = ["NO_BYPASS_HERE", "FolderBypass", "Knows", "Lets", "bypass_for"]

#: Whether the person's bypass covers this act at this moment.
Lets = Callable[[Act], Awaitable[bool]]


class Knows(Protocol):
    """What the session keeps until its end."""

    read_secrets: bool


async def _nothing(_act: Act) -> bool:
    return False


class FolderBypass:
    """Whether a step or a call of this session runs without a question."""

    def __init__(
        self,
        lets: Lets = _nothing,
        session: Callable[[], Knows | None] = lambda: None,
    ) -> None:
        self._lets, self._session = lets, session

    @property
    def after_secrets(self) -> bool:
        known = self._session()
        return known is not None and known.read_secrets

    def note(self, effect: Effect) -> None:
        """Remember before it is sent that this step reads a file with secrets."""
        known = self._session()
        if known is not None and not READS_SECRETS.isdisjoint(effect.dangers):
            known.read_secrets = True

    async def lets_step(self) -> bool:
        """Any step in the folder: the client keeps its own bounds and links."""
        return await self._lets(Act())

    async def lets_call(self, *, stays: bool, leaves: bool) -> bool:
        """A call of the run; ``stays`` says that it is a person's own act."""
        act = Act(persons_own=stays, leaves=leaves, after_secrets=self.after_secrets)
        return await self._lets(act)


#: For a session outside a served arbora, where nobody can switch the mode on.
NO_BYPASS_HERE = FolderBypass()


def bypass_for(approvals: Any, current: Callable[[], Any], session_id: str) -> Lets:
    """The mode of the person of a connection, for one session, with the rights of now."""
    check = getattr(approvals, "bypass", None)
    if check is None:
        return _nothing

    async def lets(act: Act) -> bool:
        return await check.lets(current().session, act, session_id) is not None

    return lets
