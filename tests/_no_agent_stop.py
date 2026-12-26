"""An engine of a test in which nobody has stopped all agents."""

from __future__ import annotations

from typing import Any


async def no_agent_stop(method: str, params: Any, *_rest: Any, **_more: Any) -> None:
    """The engine's answer to a read of the record of a stop: there is none."""
    assert (method, params["namespace"]) == ("KvGet", "agents.stop")
