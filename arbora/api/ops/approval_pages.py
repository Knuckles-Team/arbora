"""The pages of the approval list (ARBORA-OPS-R918.1.1).

A page of the engine can hold no item although later ones do. So the list reads on until it
has something to show, and names the place to go on from whenever more may follow.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.access.approval_leases import ACTION_APPROVAL_KIND
from arbora.core.all_pages import PagesDoNotEnd

__all__ = ["ApprovalPages"]

Found = list[tuple[Mapping[str, Any], dict[str, Any]]]
#: The statuses of a list without a state, in the order that a person reads them.
_ALL = ("active", "consumed", "revoked")
#: After so many pages with at least one item a list answers, with the place to go on.
_ENOUGH_PAGES = 16


class ApprovalPages:
    """Reads items of the approval list.

    ``shown`` gives what the caller sees of a lease, or ``None`` when it is not asked for.
    """

    def __init__(
        self, leases: Any, tenant: str, shown: Callable[[Any], dict[str, Any] | None]
    ) -> None:
        self._leases, self._tenant, self._shown = leases, tenant, shown

    async def of_status(
        self, status: str, cursor: str | None, limit: int
    ) -> tuple[Found, str | None]:
        """Up to ``limit`` items of one status, and where the next ones begin."""
        found: Found = []
        pages = 0
        while True:
            page = await self._page(status, cursor, limit - len(found))
            found += self._asked_for(page.get("leases") or ())
            after, pages = page.get("next_cursor") or None, pages + 1
            if after is not None and after == cursor:
                raise PagesDoNotEnd("the approval list names the same place twice")
            cursor = after
            if cursor is None or _is_enough(len(found), limit, pages):
                return found, cursor

    async def of_all(self, cursor: str | None, limit: int) -> tuple[Found, str | None]:
        """The same over every status; the place then names the status too."""
        status, _, inside = (cursor or _ALL[0]).partition(":")
        if status not in _ALL:
            raise ValueError("the cursor is not one of this list")
        found: Found = []
        for at in range(_ALL.index(status), len(_ALL)):
            rows, after = await self.of_status(
                _ALL[at], inside or None, limit - len(found)
            )
            found, inside = found + rows, ""
            place = _place(at, after)
            if after is not None or len(found) >= limit:
                return found, place
        return found, None

    async def _page(self, status: str, cursor: str | None, limit: int) -> Any:
        return await self._leases.list(
            tenant=self._tenant,
            kind=ACTION_APPROVAL_KIND,
            status=status,
            cursor=cursor,
            limit=limit,
        )

    def _asked_for(self, leases: Any) -> Found:
        rows = ((lease, self._shown(lease)) for lease in leases)
        return [(lease, item) for lease, item in rows if item is not None]


def _is_enough(found: int, limit: int, pages: int) -> bool:
    return found >= limit or (found > 0 and pages >= _ENOUGH_PAGES)


def _place(at: int, after: str | None) -> str | None:
    """Where a list over every status goes on: inside this one, or at the next one."""
    if after is not None:
        return f"{_ALL[at]}:{after}"
    return _ALL[at + 1] if at + 1 < len(_ALL) else None
