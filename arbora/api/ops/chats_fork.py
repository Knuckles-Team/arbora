"""Fork a conversation from an earlier own user turn (ARBORA-A2A-R001.3.2).

The declarations of ``chats.fork`` and ``chats.fork.get``. The history
selection, the copy and the new run live in ``arbora/a2a/fork.py`` behind the
``a2a_forks`` binding of the host, so this layer imports nothing of A2A.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.registry import Confirm, OpSpec, Verb
from arbora.core.a2a_errors import A2AForkRefused

SCOPE = "chats:own"
#: The fork reserves its idempotency key in the conversation storage.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"chats.fork": "arbora.a2a.storage:EngineA2AStorage"}
)

_ID = Field(min_length=1, max_length=256)


class ChatForkParams(Params):
    source_context_id: str = _ID
    source_turn_id: str = _ID
    source_revision: int = Field(ge=0)
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    edited_text: str = Field(min_length=1, max_length=32_000)
    idempotency_key: str = Field(min_length=1, max_length=256)


class ChatForkGetParams(Params):
    context_id: str = _ID


class ChatForkResult(Params):
    value: dict[str, Any]


def _forks(context: Any) -> Any:
    forks = context.services.get("a2a_forks")
    if forks is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "conversation fork unbound"})
    return forks


async def handle_chats_fork(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Fork one own user turn; a repeat of the same key returns the stored result."""
    try:
        value = await _forks(context).fork(
            params,
            tenant=str(context.caller.tenant),
            principal=str(context.caller.principal),
            session=getattr(context.caller, "session", None),
        )
    except A2AForkRefused as refused:
        raise OperationRefused(refused.code, refused.details) from None
    return {"value": value}


async def handle_chats_fork_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The lineage and run of a forked context the caller owns."""
    try:
        value = await _forks(context).get(
            params["context_id"], session=getattr(context.caller, "session", None)
        )
    except A2AForkRefused as refused:
        raise OperationRefused(refused.code, refused.details) from None
    return {"value": value}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.chats_fork"
    return (
        build_write_op(
            verb=Verb.ACT,
            op_id="chats.fork",
            summary="Fork a conversation from an earlier own user turn",
            examples=("edit this message and continue from there",),
            params=ChatForkParams,
            result=ChatForkResult,
            handler=f"{module}.handle_chats_fork",
            scope=SCOPE,
            confirm=Confirm.NONE,
        ),
        build_read_op(
            op_id="chats.fork.get",
            summary="Read the lineage and run of a forked conversation",
            examples=("where was this conversation forked from",),
            params=ChatForkGetParams,
            result=ChatForkResult,
            handler=f"{module}.handle_chats_fork_get",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "ChatForkGetParams",
    "ChatForkParams",
    "NATIVE_IDEMPOTENCY",
    "handle_chats_fork",
    "handle_chats_fork_get",
    "operations",
    "specs",
]
