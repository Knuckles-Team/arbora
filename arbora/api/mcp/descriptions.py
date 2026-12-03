"""The served tool descriptions, as data (ARBORA-FLEET-R092.5).

Each description is at most ``TOOL_DESCRIPTION_MAX_CHARS`` characters, opens with
one verb-led sentence, then holds one complete example call with ``params``
nested. The preview-and-resubmit step is one sentence in ``write``, ``act`` and
``manage``. The server instructions are bounded the same way.
"""

from __future__ import annotations

from types import MappingProxyType

#: Knob ``tool_description_max_chars`` (ARBORA-FLEET-R092.5).
TOOL_DESCRIPTION_MAX_CHARS = 600

_PREVIEW = (
    "Preview first: a call without plan_ref returns resubmit, the exact call to "
    "send unchanged to execute."
)

VERB_DESCRIPTIONS = MappingProxyType(
    {
        "find": (
            "Find operations and connector tools by name or plain words. "
            "Example: find(intent='count nodes by label', params={'limit': 5}) "
            "or find(op='memory.read'). Every result carries a ready-to-copy "
            "example call; copy it and change the values."
        ),
        "ask": (
            "Read data, state or answers without changing anything. "
            "Example: ask(op='memory.read', params={'key': 'notes'}). "
            "Params go inside params, never beside it. Copy the example from "
            "find."
        ),
        "why": (
            "Explain why something is so: a decision, a refusal or a result. "
            "Example: why(intent='why was my last call refused', params={}). "
            "Params go inside params. Use find to see which operations explain."
        ),
        "write": (
            "Write a record or change stored state. "
            "Example: write(op='workflows.run', params={'workflow_id': 'wf-1'}). "
            + _PREVIEW
        ),
        "act": (
            "Run an action, agent, workflow or connector tool. "
            "Example: act(op='fleet.call', params={'server': 'sql-mcp', "
            "'tool': 'run_query', 'arguments': {}}). " + _PREVIEW
        ),
        "manage": (
            "Configure the platform, settings, access and deployment. "
            "Example: manage(op='identity.users.enable', params={'user_id': "
            "'u-1'}). " + _PREVIEW
        ),
    }
)

LAUNCHER_DESCRIPTIONS = MappingProxyType(
    {
        "graph_task_progress_app": (
            "Launch the live task-progress app for a durable job id; the user "
            "can approve or deny when it needs input. "
            "Example: graph_task_progress_app(job_id='orch-1')."
        ),
        "graph_trace_waterfall_app": (
            "Launch the trace-waterfall app for one trace id: where a run's "
            "time and cost went, span by span. "
            "Example: graph_trace_waterfall_app(trace_id='trace-1')."
        ),
    }
)

SERVED_INSTRUCTIONS = (
    "Arbora MCP server. Six intent tools: find, ask, why, write, act, manage. "
    "Call find(intent='...') first: each result carries a ready-to-copy "
    "example, for example ask(op='eg.graph.GetNodesByLabel', params={'label': "
    "'Agent', 'limit': 10}). Params nest inside params. write, act and manage "
    "preview first, then resubmit the returned call unchanged. Connector "
    "tools run through act(op='fleet.call', params={'server': ..., 'tool': "
    "..., 'arguments': {...}}). Discover before concluding a capability is "
    "unavailable."
)

LEGACY_INSTRUCTIONS = (
    "Arbora MCP server. Six intent tools: find, ask, why, write, act, manage. "
    "Each takes action='<tool>.<op>' plus params, or a plain-words intent with "
    "action empty, for example find(action='describe'). write, act and manage "
    "preview first, then resubmit the returned plan_ref with execute=true."
)
