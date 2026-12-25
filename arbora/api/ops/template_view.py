"""What a person sees of an agent template before the start (ARBORA-OPS-R917.1)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.domain.agent_host.agent_refusal import (
    refusal_sentence,
    template_refusal,
)
from arbora.security.run_limits import named_tool, only_told

__all__ = ["template_details", "template_row"]

_LEFT_OUT = "base"
_RULES = ("never", "approval_required")


def template_row(entry: Any) -> dict[str, Any]:
    """One row of the list, without the pins, of which a template can have a thousand.

    A row of another shape than arbora knows is shown as not startable; it never takes
    the other rows with it.
    """
    shown = _mapping(entry)
    return {
        **{key: value for key, value in shown.items() if key != _LEFT_OUT},
        "start": _start(shown),
    }


def template_details(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {**entry, "start": _start(entry)}


def _start(entry: Mapping[str, Any]) -> dict[str, Any]:
    base = _mapping(entry.get("base"))
    reason = template_refusal(entry)
    return {
        "connector": _mapping(entry.get("origin")).get("connector"),
        "tools": len(_items(base.get("tools"))),
        "skills": len(_items(base.get("skills"))),
        "startable": reason is None,
        "reason": reason,
        "message": reason and refusal_sentence(reason),
        "only_told": _only_told(base),
    }


def _only_told(base: Mapping[str, Any]) -> dict[str, list[str]]:
    """The guardrails that name no tool: the agent reads them, arbora can not enforce them."""
    conduct = _mapping(_mapping(base.get("runtime")).get("conduct"))
    rules = _mapping(conduct.get("guardrails"))
    pins = _items(base.get("tools"))
    tools = {named_tool(_mapping(pin).get("component_id")) for pin in pins}
    return {rule: only_told(_items(rules.get(rule)), tools) for rule in _RULES}


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _items(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []
