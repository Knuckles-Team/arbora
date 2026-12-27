"""What a chat says and what it understands (ARBORA-MESSAGING-R007.4, R007.5, R007.6).

Everything here is text. No word of a chat approves or refuses anything: a question of a
run is shown with the way to arbora's page, and the person decides there.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .bypass_words import is_bypass_word

__all__ = [
    "Asked",
    "NOT_PRIVATE",
    "UNLINKED",
    "asked_for",
    "command_of",
    "is_at_once",
    "parts_of",
    "question_text",
    "refusal_text",
]

#: The one answer to an account that nobody linked. It says nothing about anybody.
UNLINKED = (
    "This chat is not connected. If you use this arbora, open its settings, ask for a "
    "code for this chat, and send it here as: /link CODE"
)
NOT_PRIVATE = "I work only in a private chat. Nothing was started here."
#: Commands that never wait for the run that is at work.
_AT_ONCE = frozenset({"help", "link", "status", "stop"})
#: The room of one message. The strictest platform here takes 2,000 signs, with its marks.
PART = 1_800


def command_of(text: str) -> tuple[str, str]:
    """The command at the beginning of ``text`` and the rest; no command without a slash."""
    said = text.strip()
    if not said.startswith("/"):
        return "", said
    head, _space, rest = said[1:].partition(" ")
    first, line, later = head.partition("\n")
    # A platform can put the name of the bot behind the command.
    return first.partition("@")[0].lower(), f"{later}{line}{rest}".strip()


def is_at_once(text: str) -> bool:
    return command_of(text)[0] in _AT_ONCE or is_bypass_word(text)


@dataclass(frozen=True, slots=True)
class Asked:
    """What a message asks for, in the fields of ``agents.run``."""

    text: str
    fields: Mapping[str, Any] = field(default_factory=dict)


def _inputs(lines: Sequence[str]) -> tuple[dict[str, str], list[str]]:
    """The lines ``name: value`` as inputs, and every other line."""
    given, other = {}, []
    for line in lines:
        name, colon, value = line.partition(":")
        if colon and name.strip().isidentifier() and value.strip():
            given[name.strip()] = value.strip()
        else:
            other.append(line)
    return given, other


def asked_for(text: str) -> Asked:
    """``/agent ID words`` and ``/usecase ID`` with its inputs name who does it."""
    command, rest = command_of(text)
    name, _space, words = rest.replace("\n", " \n", 1).partition(" ")
    if command == "agent" and name:
        return Asked(words.strip(), {"template": name})
    if command == "usecase" and name:
        given, other = _inputs(words.strip().splitlines())
        case = name if name.startswith("usecase/") else f"usecase/{name}"
        said = "\n".join(other).strip() or name
        return Asked(said, {"workflow": {"id": case, "inputs": given}})
    return Asked(text.strip())


def refusal_text(code: str, details: Mapping[str, Any]) -> str:
    """Why nothing was started, with what arbora says about it."""
    said = str(details.get("next_step") or details.get("reason") or code)
    missing = details.get("missing")
    if isinstance(missing, Sequence) and not isinstance(missing, str) and missing:
        names = "\n".join(f"{name}: ..." for name in missing)
        said = f"these words are missing. Write them below the command:\n{names}"
    return f"Nothing was started: {said}"


_NO_PAGE = (
    "Decide on arbora's page, under Approvals. This chat shows no link, because "
    "WEBUI_ORIGIN is not set."
)


def question_text(item: Mapping[str, Any], origin: str) -> str:
    """One question of a run: what wants to act and where the person decides.

    The arguments are not shown. The name of an item can be private and arbora can not
    tell, so it says that the page shows it.
    """
    asked_by = item.get("asked_by") or {}
    who = asked_by.get("agent") or "arbora"
    what = item.get("action_class") or item.get("op") or "a call"
    page = f"{origin.rstrip('/')}/console/approve/{item['approval_id']}"
    where = f"See what exactly it is and decide here:\n{page}" if origin else _NO_PAGE
    return (
        f"{who} asks you before it goes on.\nOperation: {item.get('op')}\n"
        f"Tool: {what}\n{where}\nAn answer in this chat decides nothing."
    )


def _cut(text: str, room: int) -> int:
    """Where a part ends: at a paragraph, a line, a word, or where the room ends."""
    for sign in ("\n\n", "\n", " "):
        found = text.rfind(sign, room // 2, room)
        if found > 0:
            return found + len(sign)
    return room


def parts_of(text: str, room: int = PART) -> tuple[str, ...]:
    """``text`` in messages that fit. Together they are the whole text."""
    left, found = text.strip() or "The run has no text to show.", []
    while len(left) > room:
        end = _cut(left, room)
        found.append(left[:end])
        left = left[end:]
    return (*found, left)


#: What a person reads about an end that has no text of its own.
ENDS: Mapping[str, str] = MappingProxyType(
    {
        "CANCELLED": "The run was stopped.",
        "UNLINKED": "This chat is not connected any more, so its work was ended.",
    }
)
