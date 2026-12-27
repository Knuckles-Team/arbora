"""What stays of a step in the folder of a person (ARBORA-ACP-R001.11.15).

The history names each step: its tool, the path or the command, how it ended and how much
it was. The text of a file is never in it. The start and the end of what a command printed
are, with a mark for what is left out; when the command names a file with secrets, only its
size is.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .dangers import READS_SECRETS, command_dangers
from .refusal_words import PROGRAM, own_refusal, state_of

__all__ = ["FILE_TOOLS", "FolderSteps"]

#: These can have the text of a file in their arguments or in their answer. The program
#: of a model is one of them.
FILE_TOOLS = frozenset(
    {
        "read_file",
        "list_files",
        "search_files",
        "edit_file",
        "write_file",
        "apply_patch",
        PROGRAM,
    }
)
_COMMAND = "run_command"
#: What a step with a file is about; everything else of it is the text of the file.
_ABOUT = ("path", "pattern", "line", "limit", "replace_all")
_TEXTS = ("old_text", "new_text", "content", "patch", "code")
#: The kept part of a command, and of the start and of the end of its output.
_LINE, _HEAD, _TAIL = 1_000, 1_800, 1_800


def _first(text: str, most: int) -> str:
    left = len(text) - most
    return text if left <= 0 else f"{text[:most]} [cut: {left} characters left out]"


def _ends(text: str) -> str:
    left = len(text) - _HEAD - _TAIL
    if left <= 0:
        return text
    return f"{text[:_HEAD]}\n[cut: {left} characters left out here]\n{text[-_TAIL:]}"


def _line(args: Mapping[str, Any]) -> str:
    words = [str(args.get("command", "")), *map(str, args.get("args") or ())]
    return " ".join(words)


def _about(args: Mapping[str, Any]) -> dict[str, Any]:
    about = {name: args[name] for name in _ABOUT if args.get(name) is not None}
    sizes = {
        name: len(args[name]) for name in _TEXTS if isinstance(args.get(name), str)
    }
    return {**about, **({"characters": sizes} if sizes else {})}


@dataclass
class FolderSteps:
    """The steps of one run that are under way."""

    #: The open steps whose output is kept, by the id of their call.
    _printing: set[str] = field(default_factory=set)
    #: Every open step, by the id of its call, with its tool.
    _open: dict[str, str] = field(default_factory=dict)

    def begun(
        self, call_id: str, tool: str, args: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """What is kept of a step in the folder; nothing for any other call."""
        if tool not in FILE_TOOLS and tool != _COMMAND:
            return None
        self._open[call_id] = tool
        if tool in FILE_TOOLS:
            return _about(args)
        line = _line(args)
        if READS_SECRETS.isdisjoint(command_dangers(line, "/")):
            self._printing.add(call_id)
        return {"command": _first(line, _LINE)}

    def ended(self, call_id: str, text: str) -> tuple[str, str] | None:
        """What is kept of the answer, and how the step ended."""
        tool = self._open.pop(call_id, None)
        if tool is None:
            return None
        refusal = own_refusal(tool, text)
        prints = call_id in self._printing
        self._printing.discard(call_id)
        if refusal:
            return refusal, state_of(refusal)
        kept = _ends(text) if prints else f"{len(text)} characters, not kept"
        return kept, state_of("")
