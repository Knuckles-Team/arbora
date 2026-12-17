"""The MCP tool descriptions, as data (ARBORA-FLEET-R092.5).

Each description is at most ``TOOL_DESCRIPTION_MAX_CHARS`` characters, opens with
one verb-led sentence, holds one complete example call with ``params`` nested,
and, for ``write``, ``act`` and ``manage``, states the preview and resubmit step
in one sentence. The examples are data: a test checks each names a registered
operation and validates against its schema.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

#: The bound on one tool description (knob ``tool_description_max_chars``).
TOOL_DESCRIPTION_MAX_CHARS = 600
#: The bound on the server instructions, which carry the registry digest.
INSTRUCTIONS_MAX_CHARS = 600

PREVIEW_SENTENCE = (
    "It previews first: send the same call again with the returned plan_ref "
    "and execute=true."
)

#: ``tool -> (opening sentence, example arguments)``.
INTENT_EXAMPLES: Mapping[str, tuple[str, dict[str, Any]]] = MappingProxyType(
    {
        "find": (
            "Find the operations and fleet tools that fit a goal.",
            {"intent": "list nodes by label"},
        ),
        "ask": (
            "Read data and answers without changing anything.",
            {
                "op": "eg.graph.GetNodesByLabel",
                "params": {"label": "Agent", "limit": 10},
            },
        ),
        "why": (
            "Explain why access, a decision or a result is the way it is.",
            {
                "op": "access.check",
                "params": {"graph": "main", "agent_id": "agent-1"},
            },
        ),
        "write": (
            "Create or change a record.",
            {
                "op": "assistant.profile.put",
                "params": {
                    "profile_id": "p1",
                    "name": "Reviewer",
                    "instructions": "Review changes.",
                },
            },
        ),
        "act": (
            "Run an action, or call a connector tool through fleet.call.",
            {
                "op": "fleet.call",
                "params": {"server": "bank", "tool": "list_accounts", "arguments": {}},
            },
        ),
        "manage": (
            "Change configuration, access or lifecycle.",
            {"op": "access.elevation.revoke", "params": {"elevation_id": "e1"}},
        ),
    }
)
_PREVIEWED = frozenset({"write", "act", "manage"})

LAUNCHER_EXAMPLES: Mapping[str, tuple[str, dict[str, Any]]] = MappingProxyType(
    {
        "graph_task_progress_app": (
            "Open the live progress view of a durable job.",
            {"job_id": "orch-1"},
        ),
        "graph_trace_waterfall_app": (
            "Open the span-by-span time and cost view of one trace.",
            {"trace_id": "t1"},
        ),
    }
)


def _call(tool: str, arguments: dict[str, Any]) -> str:
    return f"{tool}({json.dumps(arguments, separators=(',', ':'))})"


def _describe(tool: str, opening: str, arguments: dict[str, Any]) -> str:
    text = f"{opening} Example: {_call(tool, arguments)}."
    return f"{text} {PREVIEW_SENTENCE}" if tool in _PREVIEWED else text


DESCRIPTIONS = MappingProxyType(
    {
        **{
            tool: _describe(tool, opening, arguments)
            for tool, (opening, arguments) in INTENT_EXAMPLES.items()
        },
        **{
            tool: _describe(tool, opening, arguments)
            for tool, (opening, arguments) in LAUNCHER_EXAMPLES.items()
        },
    }
)


def instructions(registry_digest: str) -> str:
    """The server instructions: the surface in one sentence, then the refresh key."""
    from arbora.core import always_on

    return (
        "Call find first: it returns each match with a copyable example call. "
        "Then ask, why, write, act or manage with op and nested params. "
        f"Load these skills first: {', '.join(always_on.names())}; "
        "every other skill is found with find. "
        f"registry_digest={registry_digest}"
    )


__all__ = [
    "DESCRIPTIONS",
    "INSTRUCTIONS_MAX_CHARS",
    "INTENT_EXAMPLES",
    "LAUNCHER_EXAMPLES",
    "PREVIEW_SENTENCE",
    "TOOL_DESCRIPTION_MAX_CHARS",
    "instructions",
]
