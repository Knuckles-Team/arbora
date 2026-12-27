"""One list of a server, read whole whatever its length (ARBORA-FLEET-R068).

A server answers tools, prompts, resources and resource templates in pages. Nobody in
arbora may take the first page for the list: what is missing would look withdrawn. A
server whose list changes in the middle refuses the cursor of the old list, and then the
whole list is read again from its start.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Final

from arbora.fleet.protocol_compat import mcp_protocol_error, mcp_types_module

mcp_types = mcp_types_module()
#: How often a list that changes while it is read is begun.
READS: Final = 3

_Page = Callable[[str | None], Awaitable[Any]]


class FleetCatalogPageError(RuntimeError):
    """A list of a server could not be read whole.

    Typed (ARBORA-FLEET-R068): the listing is refused whole, never served
    partial, so a connector can never silently lose tools. The probe records
    it as the server's error and the primer retries; the last good catalog
    keeps serving meanwhile.
    """


class _CursorRefused(Exception):
    """The server does not know the cursor any more: its list has changed."""


def _pages(session: Any, method: str) -> _Page:
    """How ``session`` is asked for one page.

    A FastMCP client follows the pages itself, but ends without a word at a cursor that
    comes twice. So it is asked page by page too.
    """
    single = getattr(session, f"{method}_mcp", None)
    if single is not None:
        return lambda cursor: single(cursor=cursor)
    call = getattr(session, method)

    def page(cursor: str | None) -> Awaitable[Any]:
        if cursor is None:
            return call()
        return call(params=mcp_types.PaginatedRequestParams(cursor=cursor))

    return page


def _next_cursor(result: Any) -> str | None:
    """A page's continuation cursor, or ``None`` on the last."""
    cursor = getattr(result, "next_cursor", None)
    return cursor if isinstance(cursor, str) and cursor else None


def _refused_cursor(fault: Exception) -> bool:
    code = getattr(getattr(fault, "error", None), "code", None)
    return isinstance(fault, mcp_protocol_error()) and code == mcp_types.INVALID_PARAMS


async def _further(page: _Page, method: str, cursor: str) -> Any:
    try:
        return await page(cursor)
    except Exception as exc:
        if _refused_cursor(exc):
            raise _CursorRefused from exc
        raise FleetCatalogPageError(
            f"MCP child {method} page failed ({type(exc).__name__})"
        ) from exc


async def _once(page: _Page, method: str, field: str) -> list[Any]:
    """The list from its first to its last page.

    The first page raises unchanged, so an optional family a child does not
    implement still reads as "method not found".
    """
    result = await page(None)
    if isinstance(result, list | tuple):  # a session that has followed the pages itself
        return list(result)
    entries = list(getattr(result, field))
    seen: set[str] = set()
    while (cursor := _next_cursor(result)) is not None:
        if cursor in seen:
            raise FleetCatalogPageError(f"MCP child {method} cursor repeated")
        seen.add(cursor)
        result = await _further(page, method, cursor)
        entries.extend(getattr(result, field))
    return entries


async def list_whole(session: Any, method: str, field: str) -> list[Any]:
    """Every entry of one list family of a server.

    ARBORA-FLEET-R068/R068.1: tools, resources, resource templates and prompts
    are read cursor by cursor until a page has no ``nextCursor``. A failed
    continuation page, a repeated cursor or a list that changes at each of
    :data:`READS` reads refuses the listing whole with
    :class:`FleetCatalogPageError`; a partial list is never returned.
    """
    page = _pages(session, method)
    for _ in range(READS):
        try:
            return await _once(page, method, field)
        except _CursorRefused:
            continue
    raise FleetCatalogPageError(
        f"MCP child {method} changed during each of {READS} reads"
    )


async def list_all_tools(session: Any) -> list[Any]:
    """Every tool a child serves (ARBORA-FLEET-R068)."""
    return await list_whole(session, "list_tools", "tools")


async def list_all_prompts(session: Any) -> list[Any]:
    """Every prompt a child serves."""
    return await list_whole(session, "list_prompts", "prompts")


async def list_all_resources(session: Any) -> list[Any]:
    """Every resource a child serves."""
    return await list_whole(session, "list_resources", "resources")


__all__ = [
    "READS",
    "FleetCatalogPageError",
    "list_all_prompts",
    "list_all_resources",
    "list_all_tools",
    "list_whole",
]
