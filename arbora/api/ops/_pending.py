"""The handler of an operation that waits on a pending engine scope."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.ops.engine_calls import unavailable
from arbora.api.registry import OpSpec

#: The medulla row that decides the scope of each operation family still waiting on one
#: (ARBORA-OPS-R997, ARBORA-IDENTITY-R654). A family absent here names no row.
AWAITING_ROW: tuple[tuple[str, str], ...] = (
    ("access.share.", "MEDULLA-IDENTITY-R766"),
    ("process.", "MEDULLA-IDENTITY-R766"),
    ("access.ownership.", "MEDULLA-IDENTITY-R765"),
)


def awaiting_row(op_id: str) -> str | None:
    """The medulla row an operation waits on, or ``None`` when none is filed."""
    return next((row for prefix, row in AWAITING_ROW if op_id.startswith(prefix)), None)


async def refuse_unavailable(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Refuse without calling the engine: its pinned catalog lacks the scope."""
    row = awaiting_row(op.id)
    suffix = f"; it waits on {row}" if row else ""
    raise unavailable(f"the pinned engine does not serve this scope yet{suffix}")


def unserved_read(
    *,
    module: str,
    op_id: str,
    summary: str,
    example: str,
    params: type[Any],
    scope: str,
) -> OpSpec:
    """A read the engine does not serve yet, bound to the refusal handler.

    The handler is the module's own alias of :func:`refuse_unavailable`; the
    operation stays registered so its refusal is testable and discoverable.
    """
    from arbora.api.ops._common import build_read_op
    from arbora.api.ops.knowledge import EngineReply

    return build_read_op(
        op_id=op_id,
        summary=summary,
        examples=(example,),
        params=params,
        result=EngineReply,
        handler=f"{module}.handle_unserved",
        scope=scope,
    )


def unserved_write(
    *,
    module: str,
    op_id: str,
    summary: str,
    example: str,
    params: type[Any],
    scope: str,
    effect: Any = None,
) -> OpSpec:
    """A write the engine does not serve yet, bound to the refusal handler."""
    from arbora.api.ops._common import build_write_op
    from arbora.api.ops.knowledge import EngineReply
    from arbora.api.registry import Effect, Verb

    return build_write_op(
        verb=Verb.ACT,
        effect=effect or Effect.WRITE,
        op_id=op_id,
        summary=summary,
        examples=(example,),
        params=params,
        result=EngineReply,
        handler=f"{module}.handle_unserved",
        scope=scope,
    )
