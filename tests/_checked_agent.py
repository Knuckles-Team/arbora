"""One agent as the start check answers it, for tests of other rows."""

from __future__ import annotations

from types import SimpleNamespace

from arbora.a2a.agent_start import AgentStarts, CheckedAgent


def checked_agent(name: str, tools: tuple[str, ...] = ("find", "act")) -> CheckedAgent:
    return CheckedAgent(
        name=name,
        definition_digest="sha256:" + "a" * 64,
        instructions=f"Instructions of {name}.",
        tools=tools,
        skills={},
    )


def run_checks() -> SimpleNamespace:
    """The ``authority`` of an A2A service double: every run passes its agent check."""
    return SimpleNamespace(agents=AgentStarts())
