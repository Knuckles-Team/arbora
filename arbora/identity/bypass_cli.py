"""``arbora-identity bypass``: the host switch of ARBORA-OPS-R918.29.

``on`` writes one file as root, ``off`` deletes it and ``status`` reads it. None of them
needs the engine or the identity provider, so switching off always works.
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
    Bypass,
    read_bypass,
    remove_bypass,
    write_bypass,
)
from arbora.core.environment import read_env

__all__ = ["bypass_command"]

_HOUR_MS = 3_600_000
_REFUSED = 2
_WARNING = """\
While this mode is on, arbora approves by itself what {person} asks for through: {clients}.
That includes deleting, releases, access rights and secrets. It never includes payments,
orders, or a connector tool that does not say what it does; those still wait for {person}.
An agent with a tool that runs commands as root on this host can prolong the mode itself.
Anything an agent reads (a page, a mail, a tool result) can then lead to a critical action
without a stop. Requests that already wait stay waiting. Ends: {end}.
Switch it off with: sudo arbora-identity bypass off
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
    on = commands.add_parser("on")
    on.add_argument("--tenant", required=True)
    on.add_argument("--person", required=True, help="the person's directory id")
    on.add_argument("--client", required=True, action="append", dest="clients")
    on.add_argument("--for", type=_duration, default=DEFAULT_MS, dest="span_ms")
    commands.add_parser("off")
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
        return {"active": False}
    return {
        "active": True,
        "tenant": found.tenant,
        "person": found.person,
        "clients": list(found.clients),
        "until": _when(found.until_ms),
    }


def _switch_on(
    folder: Path, args: argparse.Namespace, now_ms: int, sudo: Callable[[str], bool]
) -> None:
    clients = tuple(dict.fromkeys(args.clients))
    end_ms = now_ms + args.span_ms
    print(
        _WARNING.format(
            person=args.person, clients=", ".join(clients), end=_when(end_ms)
        ),
        file=sys.stderr,
    )
    user = str(read_env("SUDO_USER"))
    if user and sudo(user):
        print(_NO_PASSWORD.format(user=user), file=sys.stderr)
    write_bypass(folder, Bypass(args.tenant, args.person, clients, now_ms, end_ms))


def bypass_command(
    argv: Sequence[str],
    *,
    folder: Path = BYPASS_FOLDER,
    owner: int = 0,
    now_ms: Callable[[], int] = lambda: int(time.time() * 1000),
    sudo: Callable[[str], bool] = _sudo_without_password,
) -> int:
    """Run one of the three commands; ``on`` and ``off`` need root."""
    try:
        args = _parser().parse_args(list(argv))
    except SystemExit:
        return _REFUSED
    try:
        if args.action != "status" and os.geteuid() != owner:
            raise PermissionError("run it with sudo")
        if args.action == "on":
            _switch_on(folder, args, now_ms(), sudo)
        if args.action == "off":
            remove_bypass(folder)
    except (OSError, ValueError) as error:
        detail = {"code": "BYPASS_NOT_CHANGED", "detail": str(error)}
        print(json.dumps({"command": "bypass", "ok": False, "detail": detail}))
        return _REFUSED
    state = _state(folder, now_ms(), owner)
    done = args.action == "status" or state["active"] is (args.action == "on")
    print(json.dumps({"command": "bypass", "ok": done, "detail": state}))
    return 0 if done else _REFUSED
