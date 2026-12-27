"""The pages of the approval list (ARBORA-OPS-R918.1.1).

A page of the engine can hold no item although later ones do. So the list reads on until it
has something to show, and names the place to go on from whenever more may follow.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from arbora.access.approval_leases import ACTION_APPROVAL_KIND
from arbora.core.all_pages import PagesDoNotEnd

__all__ = ["ApprovalPages", "read_items"]

Found = list[tuple[Mapping[str, Any], dict[str, Any]]]
#: What the reading of a damaged record raises: a missing or foreign field, an absurd time.
_DAMAGED = (AttributeError, LookupError, OverflowError, TypeError, ValueError)
#: The statuses of a list without a state, in the order that a person reads them.
_ALL = ("active", "consumed", "revoked")
#: After so many pages with at least one item a list answers, with the place to go on.
_ENOUGH_PAGES = 16


def _read_item(
    lease: Any, read: Callable[[Any], dict[str, Any]]
) -> dict[str, Any] | None:
    """The item of ``lease``. A damaged record is named in the log and hides no other."""
    try:
        return read(lease)
    except _DAMAGED:
        name = lease.get("lease_id") if isinstance(lease, Mapping) else None
        logging.getLogger(__name__).warning(
            "the approval item %r can not be read", str(name)[:200], exc_info=True
        )
        return None


def read_items(leases: Any, read: Callable[[Any], dict[str, Any]]) -> Found:
    """The leases that can be read, each with its item."""
    rows = ((lease, _read_item(lease, read)) for lease in leases)
    return [(lease, item) for lease, item in rows if item is not None]


class ApprovalPages:
    """Reads items of the approval list.

    ``read`` gives the item of a lease, and ``shown`` says whether the caller asked for
    the item and may see it. ``not_readable`` counts the damaged records on the way.
    """

    def __init__(
        self,
        leases: Any,
        tenant: str,
        read: Callable[[Any], dict[str, Any]],
        shown: Callable[[dict[str, Any]], bool],
    ) -> None:
        self._leases, self._tenant = leases, tenant
        self._read, self._shown = read, shown
        self.not_readable = 0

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
        found = read_items(leases, self._read)
        self.not_readable += len(leases) - len(found)
        return [row for row in found if self._shown(row[1])]


def _is_enough(found: int, limit: int, pages: int) -> bool:
    return found >= limit or (found > 0 and pages >= _ENOUGH_PAGES)


def _place(at: int, after: str | None) -> str | None:
    """Where a list over every status goes on: inside this one, or at the next one."""
    if after is not None:
        return f"{_ALL[at]}:{after}"
    return _ALL[at + 1] if at + 1 < len(_ALL) else None
