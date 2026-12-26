"""What a person is asked about: one exact change or command (ARBORA-ACP-R001.10.1).

The dangers named here help a person to read the question. They replace no check of the
client, which decides about its own folder.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from meristem.host_ports import ClientCapabilityRefused

__all__ = ["Effect", "absolute_path", "text_digest"]

#: No list of names is complete: a program can open a connection by itself. So every command
#: is asked for each time, and this only makes the plain cases visible.
_NETWORK = "reaches the network"
_ADDRESS = re.compile(r"\b(?:https?|ftp|wss?|ssh|git)://|/dev/(?:tcp|udp)/")
#: Commands by what they can do, matched against each command of a line.
_DANGERS: tuple[tuple[str, str], ...] = (
    ("deletes files", r"rm|rmdir|unlink|shred|truncate|find\b.*\s-delete|git\s+clean"),
    (
        _NETWORK,
        r"curl|wget|aria2c|ssh|scp|sftp|rsync|nc|ncat|netcat|socat|telnet|ftp|dig|host"
        r"|nslookup|ping|openssl\s+s_client|gh|glab|aws|gcloud|az|kubectl|mail|sendmail"
        r"|(?:docker|podman)\s+(?:.*\s)?(?:push|pull|login)"
        r"|git\s+(?:.*\s)?(?:clone|fetch|pull|push|ls-remote|send-email)"
        r"|(?:pip3?|npm|pnpm|yarn|cargo|uv|apt|apt-get|brew)\s+.*(?:install|add|publish)",
    ),
    ("changes a remote repository", r"git\s+(?:.*\s)?push|gh\s"),
    ("discards work", r"git\s+(?:.*\s)?(?:reset\s+--hard|checkout\s+--|restore|stash)"),
    ("runs with more rights", r"sudo|doas|su|pkexec"),
    ("changes the machine", r"systemctl|service|shutdown|reboot|mkfs\S*|dd|kill\S*"),
    ("runs text that it gets as input", r"eval|(?:ba|z|da)?sh\s*$"),
)
_COMMAND = re.compile(r"(?:^|[;&|(\n`]|\$\()\s*(?:\w+=\S*\s+)*(?:\S*/)?")
_SECRETS = re.compile(
    r"(?:^|[/\s'\"=])(?:\.env(?:\.\w+)?|\.netrc|\.pgpass|\.npmrc|\.pypirc|id_[a-z0-9]+"
    r"|credentials(?:\.\w+)?|secrets?\.\w+|\S+\.(?:pem|key|p12|pfx|kdbx)|\.(?:ssh|aws|gnupg|kube)/\S*)"
    r"(?=$|[\s'\";|&)])"
)
_OUTSIDE = re.compile(r"(?:^|[\s'\"=])(~[/\s]|~$|\.\.(?:/|\s|$)|/[^\s'\";|&)]*)")
#: A write here starts commands later or changes what the repository itself does.
_RUNS_LATER = re.compile(r"/\.(?:git|husky)/")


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


def _known_dangers(line: str) -> list[str]:
    """What the commands of the line are known to do, and an address that it names."""
    starts = [match.end() for match in _COMMAND.finditer(line)]
    found = [
        words
        for words, pattern in _DANGERS
        if any(re.match(rf"(?:{pattern})(?=$|\s|[;&|)])", line[at:]) for at in starts)
    ]
    if _ADDRESS.search(line) and _NETWORK not in found:
        found.append(_NETWORK)
    return found


def _command_dangers(line: str, root: str) -> list[str]:
    found = _known_dangers(line)
    if _SECRETS.search(line):
        found.append("names a file with secrets")
    outside = (match[1].strip() for match in _OUTSIDE.finditer(line))
    if any(not (f"{path}/".startswith(f"{root}/")) for path in outside):
        found.append("names a place outside the folder")
    return found


def _require_command(sent: Mapping[str, Any]) -> None:
    """A command is a word and words; anything else can not be shown to a person."""
    words = [sent.get("command"), *(sent.get("args") or ())]
    if not all(isinstance(word, str) and "\x00" not in word for word in words):
        raise ClientCapabilityRefused("permission_denied")


@dataclass(frozen=True)
class Effect:
    """One write or one command, exactly as the client shall do it."""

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
            return tuple(_command_dangers(" ".join(self._words), self.root))
        path = str(self.params.get("path", ""))
        found = ["changes a file with secrets"] if _SECRETS.search(path) else []
        if _RUNS_LATER.search(path):
            found.append("changes what the repository runs by itself")
        return tuple(found)

    @property
    def can_stand(self) -> bool:
        """Whether a yes for the whole session can cover it: a plain edit only."""
        return self.method == "fs/write_text_file" and not self.dangers

    @property
    def base(self) -> str | None:
        """The digest of the text that a write starts from; ``None`` for a new file."""
        before = self.params.get("oldText")
        return None if before is None else text_digest(before)
