"""The admitting connector's served prompt as a delegated run's system prompt (ARBORA-FLEET-R040.4).

The prompt is read through the served relay operations ``fleet.prompts.list`` and
``fleet.prompts.get`` (the R040.1 relay), invoked as the run's owner through the one invoke
pipeline, so the connector's admission, scopes and audit apply unchanged. The prompt text is
the rendered message texts, concatenated in order with no byte added: the bytes
``prompts/get`` returns. A connector
without a system prompt, an unserved connector, or a refused read leaves the host default
instructions in place and logs the missing surface; the run is never refused for it.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.pipeline import invoke
from arbora.api.registry import Surface
from arbora.fleet.catalog_graph import prompt_targets
from arbora.observability.gateway_metrics import DELEGATED_PROMPT_GAPS
from arbora.security.operation_result import OpError

logger = logging.getLogger(__name__)

__all__ = ["connector_system_prompt", "plan_with_system_prompt", "rendered_text"]

_LIST_PAGE = 100


def _definition(row: Mapping[str, Any]) -> Mapping[str, Any]:
    details = row.get("details")
    return {**row, **details} if isinstance(details, Mapping) else row


def _takes_no_required_argument(row: Mapping[str, Any]) -> bool:
    arguments = _definition(row).get("arguments") or ()
    return not any(isinstance(a, Mapping) and a.get("required") for a in arguments)


def rendered_text(rendered: Mapping[str, Any]) -> str:
    """The text of a rendered prompt: its text messages in order, joined with no added byte."""
    texts = [
        message["text"]
        for message in rendered.get("messages") or ()
        if isinstance(message, Mapping) and isinstance(message.get("text"), str)
    ]
    return "".join(texts)


async def _call(
    services: Any, caller: Any, op_id: str, params: dict[str, Any]
) -> Mapping[str, Any] | None:
    result = await invoke(op_id, params, caller, Surface.MCP, services=services)
    if isinstance(result, OpError) or result.code != "OK":
        logger.info("connector prompt read %s refused: %s", op_id, result.code)
        return None
    value = result.value
    return value if isinstance(value, Mapping) else None


def _system_prompt_name(listed: Mapping[str, Any] | None, server: str) -> str | None:
    """The first, by name, of ``server``'s listed prompts that frames a system prompt."""
    names = sorted(
        str(row["name"])
        for row in (listed or {}).get("items") or ()
        if _is_system_prompt(row, server)
    )
    return names[0] if names else None


def _is_system_prompt(row: Any, server: str) -> bool:
    """A listed prompt of ``server`` that declares a system-prompt target, with no argument."""
    return (
        isinstance(row, Mapping)
        and row.get("server", server) == server
        and bool(prompt_targets(_definition(row)))
        and _takes_no_required_argument(row)
    )


async def connector_system_prompt(
    services: Any, caller: Any, server: str
) -> str | None:
    """The system prompt connector ``server`` serves for its agent, or ``None``.

    The prompt declares a system-prompt target (``team.knuckles/prompt``
    ``systemPromptFor``) and needs no argument. ``None`` keeps the host default; the
    missing surface stays visible in the R040.3 census (``surface_gap: prompts``) and in
    this log line.
    """
    listed = await _call(
        services,
        caller,
        "fleet.prompts.list",
        {"servers": [server], "limit": _LIST_PAGE},
    )
    name = _system_prompt_name(listed, server)
    if name is None:
        DELEGATED_PROMPT_GAPS.labels(server=server).inc()
        logger.info(
            "connector %s serves no system prompt (surface_gap: prompts)", server
        )
        return None
    rendered = await _call(
        services, caller, "fleet.prompts.get", {"server": server, "name": name}
    )
    return (rendered_text(rendered) if rendered else "") or None


def plan_with_system_prompt(plan: Any, owner: Any) -> Any:
    """``plan`` whose instructions are the connector prompt of the native run ``owner``."""
    prompt = getattr(owner, "system_prompt", None)
    return dataclasses.replace(plan, instructions=prompt) if prompt else plan
