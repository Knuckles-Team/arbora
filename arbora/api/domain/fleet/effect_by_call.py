"""A tool whose arguments decide its effect (ARBORA-OPS-R867.6).

A command tool can read, write or destroy, and only its connector can tell from
the arguments which one a call is. Such a tool declares ``effect_by_call`` and
its ``consequences`` in the connector's accepted pack. arbora then sends the
call once and says in its metadata that no approval is present. The connector
refuses a destructive call before any effect, and every answer states the effect
the call had. This module holds that wire contract and what one such call showed;
who may use it is decided in :mod:`arbora.fleet.by_call_trust`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from arbora.api.domain.fleet.approval_meta import approval_call_kwargs

__all__ = [
    "APPROVAL_STATE_META_KEY",
    "CONSEQUENCES",
    "EFFECT_META_KEY",
    "UnapprovedCall",
    "declares_effect_by_call",
    "send_tool_call",
    "unapproved_call",
]

#: Request metadata: whether an approval of this call exists.
APPROVAL_STATE_META_KEY = "scion/approval"
#: Result metadata: the effect the call had.
EFFECT_META_KEY = "scion/effect"
#: What a call can lead to. The set is closed for a contract version: a name that
#: is not in it makes the whole declaration unknown, never empty.
CONSEQUENCES = frozenset(
    {
        "money",
        "credentials",
        "access",
        "outsiders",
        "release",
        "delete",
        "merge",
        "publish",
        "mass_send",
        "settings",
    }
)
#: The effects a call may have without an approval.
_UNAPPROVED_EFFECTS = frozenset({"read", "write"})


def _declares_consequences(names: Any) -> bool:
    return isinstance(names, list) and all(
        isinstance(name, str) and name in CONSEQUENCES for name in names
    )


def declares_effect_by_call(body: Mapping[str, Any]) -> bool:
    """Whether a pack's tool body carries the flag and a known declaration."""
    return body.get("effect_by_call") is True and _declares_consequences(
        body.get("consequences")
    )


def _is_approval_refusal(exc: BaseException) -> bool:
    """The connector's refusal before any effect.

    Only the refusal of the call itself names its effect. A refusal of a call the
    tool made inside its connector does not, and can follow an earlier effect.
    """
    data = getattr(getattr(exc, "error", None), "data", None)
    return (
        isinstance(data, Mapping)
        and data.get("reason") == "approval_required"
        and data.get("effect") == "destructive"
    )


def _stated_effect(result: Any) -> str:
    """The effect an answer states; empty for an error that states none.

    A connector states the effect of every success, and of an error after a
    possible write. A success without a known effect is ``unstated``.
    """
    meta = getattr(result, "meta", None)
    stated = meta.get(EFFECT_META_KEY) if isinstance(meta, Mapping) else None
    if stated is None and getattr(result, "is_error", False) is True:
        return ""
    known = _UNAPPROVED_EFFECTS | {"destructive"}
    return stated if isinstance(stated, str) and stated in known else "unstated"


class UnapprovedCall:
    """One call sent without an approval, and what its connector answered."""

    __slots__ = ("effect", "needs_approval", "server", "tool")

    def __init__(self, server: str, tool: str) -> None:
        self.server = server
        self.tool = tool
        #: The connector refused before any effect and asks for an approval.
        self.needs_approval = False
        #: The effect the answer states; empty without an answer that states one.
        self.effect = ""

    @property
    def broke_the_contract(self) -> bool:
        """Whether the call had an effect that needed an approval, or an unknown one."""
        return bool(self.effect) and self.effect not in _UNAPPROVED_EFFECTS

    async def send(
        self, call: Callable[..., Awaitable[Any]], arguments: Mapping[str, Any]
    ) -> Any:
        try:
            result = await call(
                self.tool, arguments, meta={APPROVAL_STATE_META_KEY: "absent"}
            )
        except Exception as exc:
            self.needs_approval = _is_approval_refusal(exc)
            raise
        self.effect = _stated_effect(result)
        return result


_CURRENT: ContextVar[UnapprovedCall | None] = ContextVar(
    "arbora_unapproved_call", default=None
)


@contextmanager
def unapproved_call(server: str, tool: str) -> Iterator[UnapprovedCall]:
    """Mark this dispatch as the one call that is sent without an approval."""
    current = UnapprovedCall(server, tool)
    token = _CURRENT.set(current)
    try:
        yield current
    finally:
        _CURRENT.reset(token)


async def send_tool_call(
    call: Callable[..., Awaitable[Any]],
    server: str,
    tool: str,
    arguments: Mapping[str, Any],
    approval_ref: str,
) -> Any:
    """Send one ``tools/call`` with its approval, or with the statement that none exists."""
    current = _CURRENT.get()
    if current is None or (current.server, current.tool) != (server, tool):
        return await call(tool, arguments, **approval_call_kwargs(approval_ref))
    return await current.send(call, arguments)
