"""The session records of arbora's clients, read for the person they name.

Arbora's process writes a record at the MCP sign-in, so a person needs no general right to
write in order to connect (ARBORA-IDENTITY-R026.2). A harness that reports its own session
writes one in the person's name. The engine shows a record to its writer only, so each
reader here asks as both. The callers compare tenant and principal before they show one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, NamedTuple

from arbora.api.ops.engine_calls import (
    PROCESS_READ_SCOPE,
    decode,
    engine_send,
    engine_send_as_process,
)

__all__ = ["HeldRecord", "session_page", "session_record"]

Rows = dict[str, Mapping[str, Any]]
#: Records asked for at a time. The page a caller asks for never sets this number:
#: otherwise a small one would cost a question for each session of other people.
_PAGE = 500
#: Pages of each writer that one request reads at most.
_PAGES = 20


class HeldRecord(NamedTuple):
    """One record, the way to change it as its writer, and who that is."""

    props: Mapping[str, Any]
    send: Callable[..., Any]
    #: Only arbora's process compares the named person with a verified sign-in.
    by_process: bool


def _rows(blob: Any) -> Rows:
    from arbora.api.ops.workstreams import workstream_props

    pairs = [
        (str(row[0]), workstream_props(row[1]))
        for row in blob or ()
        if isinstance(row, (list, tuple)) and len(row) == 2
    ]
    return {node: props for node, props in pairs if props is not None}


async def _both(context: Any, method: str, params: dict[str, Any]) -> tuple[Rows, Rows]:
    """The rows that arbora's process sees, and the ones that the caller may read."""
    process = await engine_send_as_process(
        context, method, params, scope=PROCESS_READ_SCOPE
    )
    return _rows(decode(process)), await _as_caller(context, method, params)


async def _as_caller(context: Any, method: str, params: dict[str, Any]) -> Rows:
    """The rows of the caller, who is asked only with the engine's right to read rows.

    A person without it still sees their own records of the process. A refusal of the
    engine stays one.
    """
    if PROCESS_READ_SCOPE not in context.caller.effective_scopes:
        return {}
    return _rows(decode(await engine_send(context, method, params)))


async def session_record(context: Any, node: str) -> HeldRecord | None:
    """One record and the way to change it: as its writer."""
    process, own = await _both(context, "GetNodePropertiesBatch", {"node_ids": [node]})
    if node in process:
        return HeldRecord(process[node], engine_send_as_process, True)
    return HeldRecord(own[node], engine_send, False) if node in own else None


async def session_page(
    context: Any,
    shown: Callable[[Mapping[str, Any]], bool],
    *,
    limit: int,
    after: str | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Up to ``limit`` records that ``shown`` admits, in the order of their ids.

    The place to go on from is always a record that the caller was shown.

    Raises:
        OperationRefused: the request read as much as it may and found no record to show.
    """
    found: list[dict[str, Any]] = []
    for _ in range(_PAGES):
        rows, after = await _next_rows(context, shown, after)
        found += rows
        if after is None or len(found) > limit:
            break
    return found[:limit], _go_on_after(found[:limit], len(found) > limit or after)


async def _next_rows(
    context: Any, shown: Callable[[Mapping[str, Any]], bool], after: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    from arbora.identity.client_session import CLIENT_SESSION_LABEL

    params = {"label": CLIENT_SESSION_LABEL, "limit": _PAGE, "after": after}
    rows, end = _joined(*await _both(context, "GetNodesByLabel", params), _PAGE)
    return [{**row, "id": node} for node, row in rows.items() if shown(row)], end


def _go_on_after(shown: list[dict[str, Any]], more: Any) -> str | None:
    """The last shown record when there may be more; nobody else's id is ever named."""
    from arbora.api.invoke.pipeline import OperationRefused

    if not more:
        return None
    if not shown:
        raise OperationRefused("UNAVAILABLE", {"reason": "too_many_sessions_to_read"})
    return str(shown[-1]["id"])


def _joined(process: Rows, own: Rows, limit: int) -> tuple[Rows, str | None]:
    """The rows of both pages in order, and the id to go on after.

    A full page ends at its last id, and nobody knows its next row. So nothing after the
    first such end counts yet.
    """
    end = min((max(p) for p in (process, own) if len(p) >= limit), default=None)
    rows = {**own, **process}
    return {n: rows[n] for n in sorted(rows) if end is None or n <= end}, end
