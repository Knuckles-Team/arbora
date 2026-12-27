"""The arguments and the refusals of a prompt that a connector serves (ARBORA-HOST-R038.10)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from arbora.api.errors import FleetRefusal, fleet_detail

_MISSING_PROMPT_ARGUMENTS = re.compile(
    r"[Mm]issing required arguments?:\s*\{([^}]{0,2000})\}"
)


def _argument_names(text: str) -> list[str]:
    names = (part.strip().strip("'\"") for part in text.split(","))
    return sorted(
        {name for name in names if re.fullmatch(r"[A-Za-z_][\w.-]{0,127}", name)}
    )


def _require_prompt_arguments(item: Any, supplied: Mapping[str, Any]) -> None:
    """Refuse a prompt call that omits an argument the prompt declares required.

    ARBORA-OPS-R009.4 (gap G10): the refusal names the missing arguments, and
    nothing is sent to the child.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    schema = getattr(item, "schema", None) or {}
    required = schema.get("required") if isinstance(schema, Mapping) else None
    declared = [str(name) for name in required or () if isinstance(name, str)]
    missing = sorted(name for name in declared if name not in supplied)
    if missing:
        raise OperationRefused(
            "INVALID_ARGUMENT",
            {"reason": "the prompt needs these arguments", "missing": missing},
        )


def _with_listed_details(rendered: Any, details: Mapping[str, Any] | None) -> Any:
    """Add the prompt's listed title, arguments and role ``_meta`` (R076).

    A connector carries a prompt's role, goal, topic, tone, style and agent
    definition in its ``prompts/list`` ``_meta``; the rendered result alone
    holds only the directive. Rendered ``_meta`` keys win over listed ones.
    """
    if not isinstance(rendered, dict) or not details:
        return rendered
    merged = {**{k: v for k, v in details.items() if k != "_meta"}, **rendered}
    listed_meta = details.get("_meta")
    if isinstance(listed_meta, Mapping):
        merged["_meta"] = {**listed_meta, **(rendered.get("_meta") or {})}
    return merged


def _prompt_refusal(exc: Exception, server: str, name: str) -> Exception:
    """The typed refusal for a child's failure to render one prompt.

    A child that reports missing arguments (FastMCP answers them as an internal
    error) is ``INVALID_ARGUMENT`` naming them. A refusal that is already typed
    passes through. Any other child error is the child's own ``CHILD_REFUSED``
    with its redacted detail, never ``INTERNAL``.
    """
    from arbora.api.errors import EngineRefusal
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.fleet.child_resilience import MCPError, is_transient_child_death

    if isinstance(exc, (OperationRefused, FleetRefusal, EngineRefusal)):
        return exc
    if not isinstance(exc, MCPError) or is_transient_child_death(exc):
        return exc
    text = str(getattr(getattr(exc, "error", None), "message", "") or exc)
    found = _MISSING_PROMPT_ARGUMENTS.search(text)
    if found is not None:
        missing = _argument_names(found.group(1))
        if missing:
            return OperationRefused(
                "INVALID_ARGUMENT",
                {"reason": "the prompt needs these arguments", "missing": missing},
            )
    return FleetRefusal(
        code="CHILD_REFUSED", server=server, tool=name, detail=fleet_detail(text)
    )
