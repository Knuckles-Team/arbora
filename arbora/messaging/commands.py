"""Universal messaging command registry (CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher).

One command spec for every messaging service and the terminal front end. Each platform with
a command menu shows it (Telegram ``setMyCommands``). The commands of a chat are done by
:mod:`arbora.messaging.chat_runs`; a chat menu names no command that nobody does.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["COMMANDS", "HELP", "MessagingCommand", "command_specs", "describe"]

_CHAT, _TERMINAL = "messaging", "terminal"


@dataclass(frozen=True)
class MessagingCommand:
    """One command, and the surfaces that do it."""

    name: str
    description: str
    surfaces: tuple[str, ...] = (_TERMINAL,)


COMMANDS: tuple[MessagingCommand, ...] = (
    MessagingCommand("help", "Show the commands", (_CHAT, _TERMINAL)),
    MessagingCommand("status", "Show what is at work", (_CHAT, _TERMINAL)),
    MessagingCommand("new", "Begin a new conversation", (_CHAT,)),
    MessagingCommand("stop", "Stop the run that is at work", (_CHAT,)),
    MessagingCommand("agent", "Name who does it: /agent ID your words", (_CHAT,)),
    MessagingCommand(
        "usecase", "Start a use case: /usecase ID, then a line for each input", (_CHAT,)
    ),
    MessagingCommand("bypass", "Show the approval bypass; 'off' ends it", (_CHAT,)),
    MessagingCommand("link", "Connect this chat: /link CODE", (_CHAT,)),
    MessagingCommand("tools", "Describe the tools, skills, and MCP fleet available"),
    MessagingCommand("skill", "Run a skill by name: /skill <name> [args]"),
    MessagingCommand("model", "Show or set the model"),
    MessagingCommand("agents", "List available agents"),
    MessagingCommand("goal", "Show or set the current goal"),
    MessagingCommand("sdd", "Spec-driven development: turn a request into a plan"),
)


def command_specs(surface: str | None = None) -> list[dict[str, str]]:
    """The commands of one surface (``messaging``/``terminal``), or all of them."""
    return [
        {"command": c.name, "description": c.description}
        for c in COMMANDS
        if surface is None or surface in c.surfaces
    ]


def describe(name: str) -> str | None:
    """The one description of a command."""
    cmd = next((c for c in COMMANDS if c.name == name.lstrip("/").lower()), None)
    return cmd.description if cmd else None


#: The answer to ``/help`` in a chat.
HELP = "\n".join(
    [
        "Write what you want to know or have done. Commands:",
        *(f"/{c['command']} - {c['description']}" for c in command_specs(_CHAT)),
    ]
)
