"""How one step in the folder of a person is put to them (ARBORA-ACP-R001.10.1)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

import acp
from acp import schema

from .coding_session import ClientCapability
from .effects import Effect

__all__ = ["about", "options", "preview", "question"]

_KINDS: Mapping[str, Any] = MappingProxyType(
    {
        ClientCapability.TERMINAL_CREATE: "execute",
        ClientCapability.READ_TEXT_FILE: "read",
    }
)


def about(effect: Effect) -> dict[str, Any]:
    """What a yes is bound to, and what the person should look at."""
    dangers = list(effect.dangers)
    return {"digest": effect.digest, "folder": effect.root, "dangers": dangers}


def question(effect: Effect, call_id: str) -> Any:
    return schema.ToolCallUpdate(
        tool_call_id=call_id,
        title=f"Permission: {effect.method}",
        status="pending",
        kind=_KINDS.get(effect.method, "edit"),
        content=preview(effect),
        raw_input=_command(effect),
    )


def options(effect: Effect) -> list[schema.PermissionOption]:
    """No is the first answer. A yes for the session names what it covers."""
    options = [
        schema.PermissionOption(option_id="reject", name="No", kind="reject_once"),
        schema.PermissionOption(
            option_id="allow_once", name="Yes, this once", kind="allow_once"
        ),
    ]
    if effect.can_stand and effect.method == ClientCapability.WRITE_TEXT_FILE:
        options.append(
            schema.PermissionOption(
                option_id="allow_always",
                name=f"Yes, edits inside {effect.root}, until this session ends",
                kind="allow_always",
            )
        )
    return options


def _command(effect: Effect) -> dict[str, Any] | None:
    if effect.method != ClientCapability.TERMINAL_CREATE:
        return None
    return {key: effect.params.get(key) for key in ("command", "args", "cwd")}


def preview(effect: Effect) -> list[Any]:
    """The exact change, command or file that the question is about."""
    if effect.method == ClientCapability.TERMINAL_CREATE:
        return [acp.tool_content(acp.text_block(effect.line))]
    sent = effect.params
    if effect.method == ClientCapability.READ_TEXT_FILE:
        return [acp.tool_content(acp.text_block(sent["path"]))]
    return [acp.tool_diff_content(sent["path"], sent["content"], sent.get("oldText"))]
