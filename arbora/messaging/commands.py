"""Universal messaging command registry (CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher).

ONE command spec, surfaced identically across every messaging service — registered on each
platform via its native mechanism (Telegram ``setMyCommands``, Slack/Mattermost slash
commands) and importable by agent-terminal-ui — so the user gets the **same** commands
everywhere instead of per-platform menus. Built-in commands are answered here
from the process's own state and read nothing from the graph;
agent-owned and unknown commands fall through to the messaging agent.

CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher — Universal cross-platform messaging command registry
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MessagingCommand:
    """One command in the universal registry.

    ``builtin`` True → handled by :func:`handle_command` (a deterministic reply); False →
    falls through to the agent/model (for example, ``/skill`` is interpreted by
    the agent).
    """

    name: str
    description: str
    builtin: bool
    # Which surfaces expose this command (CONCEPT:MERISTEM-ECO.messaging.shared-by-every-messaging). Both by default; terminal-ui
    # consumes the same registry so chat and TUI commands stay in lockstep.
    surfaces: tuple[str, ...] = ("messaging", "terminal")


# The single source of truth (CONCEPT:MERISTEM-ECO.messaging.shared-by-every-messaging) — shared by every messaging platform AND
# agent-terminal-ui so the same commands mean the same thing on every surface.
COMMANDS: tuple[MessagingCommand, ...] = (
    MessagingCommand("help", "Show what this assistant can do and list commands", True),
    MessagingCommand("status", "Show messaging + agent status", True),
    MessagingCommand(
        "tools", "Describe the tools, skills, and MCP fleet available", False
    ),
    MessagingCommand("skill", "Run a skill by name: /skill <name> [args]", False),
    # Cross-surface commands (terminal-ui already implements these; the registry is the
    # canonical name+description so both surfaces stay aligned).
    MessagingCommand("model", "Show or set the model", False, surfaces=("terminal",)),
    MessagingCommand("agents", "List available agents", False),
    MessagingCommand("goal", "Show or set the current goal", False),
    MessagingCommand(
        "sdd", "Spec-driven development: turn a request into a plan", False
    ),
)


def command_specs(surface: str | None = None) -> list[dict[str, str]]:
    """Command specs for a surface (``messaging``/``terminal``), or all (CONCEPT:MERISTEM-ECO.messaging.shared-by-every-messaging).

    Used for per-platform registration (Telegram setMyCommands) and agent-terminal-ui help.
    """
    return [
        {"command": c.name, "description": c.description}
        for c in COMMANDS
        if surface is None or surface in c.surfaces
    ]


def describe(name: str) -> str | None:
    """Canonical description for a command name (the single source of truth)."""
    cmd = next((c for c in COMMANDS if c.name == name.lstrip("/").lower()), None)
    return cmd.description if cmd else None


def _parse(content: str) -> tuple[str, str] | None:
    """Return (command_name, args) for a leading ``/cmd``, else None."""
    s = (content or "").strip()
    if not s.startswith("/"):
        return None
    head, _, rest = s[1:].partition(" ")
    # Telegram allows "/cmd@botname"; strip the bot suffix.
    name = head.split("@", 1)[0].lower()
    return name, rest.strip()


#: The answer to ``/help``: the commands that this module answers itself.
HELP = "\n".join(
    [
        "I'm your meristem assistant. Commands:",
        *(f"/{c.name} — {c.description}" for c in COMMANDS if c.builtin),
    ]
)


async def handle_command(content: str, *, service: Any) -> str | None:
    """Handle a built-in command and return its reply, or None to fall through to the agent.

    CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher — the single inbound command dispatcher used by every platform.
    """
    parsed = _parse(content)
    if parsed is None:
        return None
    name, _args = parsed
    cmd = next((c for c in COMMANDS if c.name == name), None)
    if cmd is None or not cmd.builtin:
        # Unknown command, or one the agent/model handles, falls through.
        return None

    if name == "help":
        return HELP
    if name == "status":
        try:
            return "status: " + json.dumps(service.status())
        except Exception:
            logging.getLogger(__name__).debug("fail-closed fallback", exc_info=True)
            return "status: unavailable"
    return None
