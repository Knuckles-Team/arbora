"""What is running now: connector versions and offered built-in agents.

The use-case prompts are served against two live facts (ARBORA-FLEET-R099.3,
R127): the version each admitted connector reported at its last handshake, and
the built-in agents whose capabilities have admitted providers.
"""

from __future__ import annotations

from typing import Any

from arbora.builtin_agents import BUILTIN_AGENTS
from arbora.core.builtin_offering import offerings

__all__ = ["offered_builtin_agents", "running_versions"]


def running_versions(fleet_mux: Any) -> dict[str, str]:
    """Each connector's reported version, from the onboarding handshake records."""
    records = getattr(fleet_mux, "_fleet_onboarding", None) or {}
    return {
        name: str(record["server_version"])
        for name, record in records.items()
        if isinstance(record, dict) and record.get("server_version")
    }


def offered_builtin_agents(declarations: Any) -> frozenset[str]:
    """The built-in agents whose every capability has an admitted provider."""
    return frozenset(
        agent
        for agent, offer in offerings(BUILTIN_AGENTS, declarations).items()
        if offer.offered
    )
