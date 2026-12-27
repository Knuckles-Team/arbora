"""What a person is asked about: one exact change or command (ARBORA-ACP-R001.10.1).

The dangers named here help a person to read the question. They replace no check of the
client, which decides about its own folder.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from meristem.host_ports import ClientCapabilityRefused

from arbora.core.operator_files import is_operator_file, names_operator_file

from .dangers import command_dangers, path_dangers

__all__ = ["Effect", "absolute_path", "spare_the_operators_files", "text_digest"]


def text_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def absolute_path(path: Any, root: str) -> str:
    """The path of the client below ``root``; the client still follows its links."""
    if not isinstance(path, str) or not path or "\\" in path or "\x00" in path:
        raise ClientCapabilityRefused("permission_denied")
    absolute = posixpath.normpath(posixpath.join(root, path))
    if posixpath.commonpath((root, absolute)) != root:
        raise ClientCapabilityRefused("permission_denied")
    return absolute


def _require_command(sent: Mapping[str, Any]) -> None:
    """A command is a word and words; anything else can not be shown to a person."""
    words = [sent.get("command"), *(sent.get("args") or ())]
    if not all(isinstance(word, str) and "\x00" not in word for word in words):
        raise ClientCapabilityRefused("permission_denied")


def spare_the_operators_files(effect: Effect, *, links: bool) -> None:
    """No yes lets an agent change what arbora starts (ARBORA-FLEET-R101.33).

    ``links`` says that the folder lies on this machine, so that a link in it is followed.
    """
    sent = effect.params
    if effect.method == "terminal/create":
        kept = names_operator_file(effect.line, sent["cwd"], links=links)
    else:
        writes = effect.method == "fs/write_text_file"
        kept = writes and is_operator_file(sent["path"], links=links)
    if kept:
        raise ClientCapabilityRefused("permission_denied")


@dataclass(frozen=True)
class Effect:
    """One read, write or command, exactly as the client shall do it."""

    method: str
    root: str
    params: Mapping[str, Any]

    @classmethod
    def of(cls, method: str, params: Mapping[str, Any], root: str) -> Effect:
        """The effect with its path or folder made absolute."""
        exact = dict(params)
        if method == "terminal/create":
            _require_command(exact)
            exact["cwd"] = absolute_path(exact.get("cwd") or ".", root)
        elif "path" in exact:
            exact["path"] = absolute_path(exact["path"], root)
        return cls(method, root, exact)

    @cached_property
    def digest(self) -> str:
        """The one thing that a yes is for."""
        facts = [self.method, self.root, sorted(self.params.items())]
        return text_digest(json.dumps(facts, ensure_ascii=False))

    @property
    def _words(self) -> list[str]:
        return [str(self.params["command"]), *(self.params.get("args") or ())]

    @property
    def line(self) -> str:
        """The command as a person reads it: each argument stays one argument."""
        return shlex.join(self._words) if len(self._words) > 1 else self._words[0]

    @cached_property
    def dangers(self) -> tuple[str, ...]:
        if self.method == "terminal/create":
            return command_dangers(" ".join(self._words), self.root)
        reads = self.method == "fs/read_text_file"
        return path_dangers(str(self.params.get("path", "")), reads=reads)

    @property
    def can_stand(self) -> bool:
        """Whether it can go without a yes of its own: a plain read or a plain edit."""
        plain = self.method in ("fs/read_text_file", "fs/write_text_file")
        return plain and not self.dangers

    @property
    def base(self) -> str | None:
        """The digest of the text that a write starts from; ``None`` for a new file."""
        before = self.params.get("oldText")
        return None if before is None else text_digest(before)
