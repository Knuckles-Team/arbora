"""Reading a list of the engine to its end (ARBORA-OPS-R918.1.1).

The engine ends a page after a number of records that it looked at, of any kind. So a page
can be short, or empty, although a later one holds more. Only a page without a cursor is
the last one, and a caller that stops earlier has to say so.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from typing import Any

__all__ = ["PagesDoNotEnd", "all_pages", "all_pages_now", "after_last_row"]


class PagesDoNotEnd(RuntimeError):
    """The engine named the same place again, so the list has no end."""


def _cursor_of(page: Any) -> Any:
    return page.get("next_cursor") if isinstance(page, Mapping) else None


def _next(cursor: Any, after: Any) -> Any:
    """The place of the next page, or ``None`` after the last one."""
    if after and after == cursor:
        raise PagesDoNotEnd("the list names the same place twice")
    return after or None


def after_last_row(limit: int, id_of: Callable[[Any], str]) -> Callable[[Any], Any]:
    """For a list that goes on after its last row: that row, unless the page is short."""

    def follow(rows: Any) -> str | None:
        return id_of(rows[-1]) if rows and len(rows) >= limit else None

    return follow


async def all_pages(
    read: Callable[[Any], Awaitable[Any]], follow: Callable[[Any], Any] = _cursor_of
) -> AsyncIterator[Any]:
    """Every page of a list; ``read`` takes the place where a page begins."""
    page = await read(None)
    cursor = _next(None, follow(page))
    yield page
    while cursor is not None:
        page = await read(cursor)
        cursor = _next(cursor, follow(page))
        yield page


def all_pages_now(
    read: Callable[[Any], Any], follow: Callable[[Any], Any] = _cursor_of
) -> Iterator[Any]:
    """The same for a reader that blocks its thread."""
    page = read(None)
    cursor = _next(None, follow(page))
    yield page
    while cursor is not None:
        page = read(cursor)
        cursor = _next(cursor, follow(page))
        yield page
