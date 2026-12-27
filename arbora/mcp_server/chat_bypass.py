"""The approval bypass of a person whom the operator linked to a chat (ARBORA-OPS-R918.29.7).

It can only read the mode and end it. The link of a sender names the person's account at the
identity provider, and the directory says who that is, as at every other door.
"""

from __future__ import annotations

from typing import Any

from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_switch import EVERY_SESSION

__all__ = ["LinkedBypass"]

_PATH = "/console/bypass"


class LinkedBypass:
    """What the channel handler may ask about the mode."""

    def __init__(self, bypass: BypassApprovals, authority: Any, origin: str) -> None:
        self._switch, self._authority = bypass.switch, authority
        self.page = f"{origin}{_PATH}"

    async def _person(self, principal: str) -> tuple[str, str] | None:
        """Tenant and directory id of the person, while the host allows them the mode."""
        host = self._switch.allowance_of_host()
        if host is None:
            return None
        found = await self._authority.person_of(host.tenant, principal, here=False)
        return (host.tenant, found) if found in host.people else None

    async def ends(self, principal: str) -> list[tuple[str, int]] | None:
        whose = await self._person(principal)
        if whose is None:
            return None
        return [
            (one.session, one.until_ms) for one in await self._switch.standing(*whose)
        ]

    async def off(self, principal: str) -> bool:
        whose = await self._person(principal)
        return whose is None or await self._switch.off(*whose, EVERY_SESSION)
