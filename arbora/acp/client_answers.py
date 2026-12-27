"""What a client sends back is content: bounded, checked and never trusted (ARBORA-ACP-R001.11.9)."""

from __future__ import annotations

from typing import Any

from meristem.host_ports import ClientCapabilityRefused

from .limits import AcpLimits

__all__ = ["checked_name", "checked_text"]

_NAME_CHARS = 256


def checked_text(value: Any, most: int) -> str:
    """The text of an answer, or a refusal of this one step."""
    if not isinstance(value, str):
        raise ClientCapabilityRefused("invalid_response")
    try:
        size = len(value.encode())
    except UnicodeEncodeError:
        raise ClientCapabilityRefused("invalid_response") from None
    if size > most:
        limit = AcpLimits.setting("request_bytes")
        raise ClientCapabilityRefused("request_limit", limit=limit)
    return value


def checked_name(value: Any) -> str:
    """A name that the client gave to something, such as a command that it started."""
    name = checked_text(value, _NAME_CHARS * 4)
    if not 0 < len(name) <= _NAME_CHARS or not name.isprintable():
        raise ClientCapabilityRefused("invalid_response")
    return name
