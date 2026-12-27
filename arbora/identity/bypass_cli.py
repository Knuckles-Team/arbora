"""``arbora-identity bypass``: the host switch of ARBORA-OPS-R918.29.

``allow`` writes one file as root, ``forbid`` deletes it and ``status`` reads it. None of them
needs the engine or the identity provider, so ending it always works. The file switches
nothing on: each person does that at arbora's own page, within what the file allows.

Without sign-in the tenant is ``local``, the person ``anonymous`` and the client ``local``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from arbora.access.bypass import (
    BYPASS_FOLDER,
    DAY_MS,
    DEFAULT_MS,
    MAX_MS,
    Allowance,
    read_bypass,
    remove_bypass,
    write_bypass,
)
from arbora.core.environment import read_env

__all__ = ["bypass_command"]

_HOUR_MS = 3_600_000
_REFUSED = 2
_WARNING = """\
These people may switch the mode on for themselves at arbora's own page: {people}.
While it is on, arbora approves by itself what they ask for through: {clients}.
That includes deleting and releases, and each command in a folder they work in. It never
includes payments, orders, rights and people, or a connector tool that does not say what
it does; those still wait for a person.
An agent with a tool that runs commands as root on this host can extend this itself.
Anything an agent reads (a page, a mail, a tool result) can then lead to a critical action
without a stop. Requests that already wait stay waiting. The permission ends: {end}.
End it for everybody with: sudo arbora-identity bypass forbid
"""
_NO_PASSWORD = """\
WARNING: sudo asks {user} for no password on this host. Every program of that account,
an agent too, can switch this mode on. Only a password for sudo changes that.
"""


def _duration(text: str) -> int:
    """``8h`` or ``3d`` in milliseconds."""
    found = re.fullmatch(r"([1-9]\d{0,3})([hd])", text)
    span = int(found[1]) * (_HOUR_MS if found[2] == "h" else DAY_MS) if found else 0
    if not 0 < span <= MAX_MS:
        raise argparse.ArgumentTypeError("give hours or days, at most 30d")
    return span


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arbora-identity bypass")
    commands = parser.add_subparsers(dest="action", required=True)
    allow = commands.add_parser("allow")
    allow.add_argument("--tenant", required=True)
    allow.add_argument(
        "--person",
        required=True,
        action="append",
        dest="people",
        help="the person's directory id; can be given more than once",
    )
    allow.add_argument("--client", required=True, action="append", dest="clients")
    allow.add_argument(
        "--longest",
        type=_duration,
        default=DEFAULT_MS,
        dest="longest_ms",
        help="how long one switching on is good for",
    )
    allow.add_argument("--for", type=_duration, default=MAX_MS, dest="span_ms")
    commands.add_parser("forbid")
    commands.add_parser("status")
    return parser


def _sudo_without_password(user: str) -> bool:
    """Whether ``user`` becomes root on this host without a password."""
    asked = ["sudo", "-n", "-u", user, "sudo", "-k", "-n", "true"]
    try:
        done = subprocess.run(asked, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _when(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, UTC).isoformat(timespec="minutes")


def _state(folder: Path, now_ms: int, owner: int) -> dict[str, Any]:
    found = read_bypass(folder, now_ms, owner=owner, by_the_host=True)
    if found is None:
        return {"allowed": False}
    return {
        "allowed": True,
        "tenant": found.tenant,
        "people": list(found.people),
        "clients": list(found.clients),
        "longest_hours": found.longest_ms / _HOUR_MS,
        "until": _when(found.until_ms),
    }


def _allow(
    folder: Path, args: argparse.Namespace, now_ms: int, sudo: Callable[[str], bool]
) -> None:
    people, clients = (
        tuple(dict.fromkeys(names)) for names in (args.people, args.clients)
    )
    end_ms = now_ms + args.span_ms
    warning = _WARNING.format(
        people=", ".join(people), clients=", ".join(clients), end=_when(end_ms)
    )
    print(warning, file=sys.stderr)
    user = str(read_env("SUDO_USER"))
    if user and sudo(user):
        print(_NO_PASSWORD.format(user=user), file=sys.stderr)
    longest = args.longest_ms
    write_bypass(
        folder, Allowance(args.tenant, people, clients, longest, now_ms, end_ms)
    )


def bypass_command(
    argv: Sequence[str],
    *,
    folder: Path = BYPASS_FOLDER,
    owner: int = 0,
    now_ms: Callable[[], int] = lambda: int(time.time() * 1000),
    sudo: Callable[[str], bool] = _sudo_without_password,
) -> int:
    """Run one of the three commands; ``allow`` and ``forbid`` need root."""
    try:
        args = _parser().parse_args(list(argv))
    except SystemExit:
        return _REFUSED
    try:
        if args.action != "status" and os.geteuid() != owner:
            raise PermissionError("run it with sudo")
        if args.action == "allow":
            _allow(folder, args, now_ms(), sudo)
        if args.action == "forbid":
            remove_bypass(folder)
    except (OSError, ValueError) as error:
        detail = {"code": "BYPASS_NOT_CHANGED", "detail": str(error)}
        print(json.dumps({"command": "bypass", "ok": False, "detail": detail}))
        return _REFUSED
    state = _state(folder, now_ms(), owner)
    done = args.action == "status" or state["allowed"] is (args.action == "allow")
    print(json.dumps({"command": "bypass", "ok": done, "detail": state}))
    return 0 if done else _REFUSED
