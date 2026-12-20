"""A fleet whose connectors provide capabilities, for the built-in agent tests."""

from __future__ import annotations

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

from arbora.builtin_agents import ALLOWED_REQUIRES
from arbora.core.capability_definitions import class_capability
from arbora.fleet.declarations import Declarations
from tests.api.test_agent_library_ops import _context as _bare_context


def declarations_providing(
    classes: Iterable[str], connector: str = "fixture-mcp"
) -> Declarations:
    """One admitted connector that declares each capability class by its id."""
    declarations = Declarations()
    declarations.remember(
        connector,
        {
            "capabilities": [
                {"id": class_capability(c), "tool": f"{class_capability(c)}_tool"}
                for c in classes
            ]
        },
    )
    declarations.remember_deployed(connector, SimpleNamespace(admitted=True))
    return declarations


def context_providing(classes: Iterable[str] = ALLOWED_REQUIRES) -> Any:
    """A request context over a fleet that provides ``classes`` (all by default)."""
    context = _bare_context()
    context.services = {"fleet_declarations": declarations_providing(classes)}
    return context


class MemoryLedger:
    """The retirement data of the registrar, held in memory for a test."""

    def __init__(self) -> None:
        self.by: dict[str, str] = {}

    async def retired_by(self, _context: Any, agent_id: str) -> str:
        return self.by.get(agent_id, "none")

    async def record(self, _context: Any, agent_id: str, who: str) -> None:
        self.by[agent_id] = who
