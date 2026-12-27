"""The approval bypass of a person who linked a chat account (ARBORA-OPS-R918.29.7).

It can only read the mode and end it. The link of a sender names the person of the
directory.
"""

from __future__ import annotations

from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_switch import EVERY_SESSION

__all__ = ["LinkedBypass"]

_PATH = "/console/bypass"


class LinkedBypass:
    """What the channel handler may ask about the mode."""

    def __init__(self, bypass: BypassApprovals, origin: str) -> None:
        self._switch = bypass.switch
        self.page = f"{origin}{_PATH}"

    def _person(self, principal: str) -> tuple[str, str] | None:
        """Tenant and directory id of the person, while the host allows them the mode."""
        host = self._switch.allowance_of_host()
        if host is None or principal not in host.people:
            return None
        return host.tenant, principal

    async def ends(self, principal: str) -> list[tuple[str, int]] | None:
        whose = self._person(principal)
        if whose is None:
            return None
        return [
            (one.session, one.until_ms) for one in await self._switch.standing(*whose)
        ]

    async def off(self, principal: str) -> bool:
        whose = self._person(principal)
        return whose is None or await self._switch.off(*whose, EVERY_SESSION)
