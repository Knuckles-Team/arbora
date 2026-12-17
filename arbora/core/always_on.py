"""The always-on skill declaration, as data (ARBORA-HARNESS-PLUGINS-R022).

One file, ``always_on.toml``, names the skills every harness bundle carries, the
skills the door presents first to any MCP client and the skills the engine keeps in
its always-on tier. Four groups, all on by default. A group is switched off by a
configuration layer (``layers.groups_off``) before the bundle is composed; the
declaration itself never changes at run time.
"""

from __future__ import annotations

import math
import re
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

GROUPS: tuple[str, ...] = ("use", "build", "research", "develop")
DECLARATION = Path(__file__).with_name("always_on.toml")
#: Tokens one skill costs at session start: its name and description plus the
#: harness framing, estimated at 3.5 characters a token (a deliberate upper bound
#: for English prose; no tokenizer is installed with arbora).
CHARS_PER_TOKEN = 3.5
FRAMING_CHARS = 24
#: The budget for the whole set (ARBORA-HARNESS-PLUGINS-R023).
BUDGET_TOKENS = 2500
_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_WHY_MAX = 200


class AlwaysOnRefused(ValueError):
    """The declaration is malformed."""


@dataclass(frozen=True)
class Entry:
    group: str
    name: str
    repository: str
    why: str


def _entry(row: dict[str, str]) -> Entry:
    """One validated entry."""
    if set(row) != {"group", "name", "repository", "why"}:
        raise AlwaysOnRefused(f"entry keys: {sorted(row)}")
    entry = Entry(**row)
    if entry.group not in GROUPS:
        raise AlwaysOnRefused(f"unknown group {entry.group!r}")
    if len(entry.name) > 64 or not _NAME.match(entry.name):
        raise AlwaysOnRefused(f"skill name {entry.name!r}")
    if not entry.repository or not (0 < len(entry.why) <= _WHY_MAX):
        raise AlwaysOnRefused(f"{entry.name}: repository and why are required")
    return entry


def parse(text: str) -> tuple[Entry, ...]:
    """The entries of a declaration; every group has an entry, no name repeats."""
    entries = [_entry(row) for row in tomllib.loads(text).get("skill", [])]
    names = [e.name for e in entries]
    if len(set(names)) != len(names):
        raise AlwaysOnRefused("a skill is declared twice")
    missing = set(GROUPS) - {e.group for e in entries}
    if missing:
        raise AlwaysOnRefused(f"group without a skill: {sorted(missing)}")
    return tuple(entries)


def load() -> tuple[Entry, ...]:
    return parse(DECLARATION.read_text(encoding="utf-8"))


def names(groups_off: Iterable[str] = (), extra: Sequence[str] = ()) -> tuple[str, ...]:
    """The skill names to carry: every group not switched off, then ``extra``."""
    off = set(groups_off)
    unknown = off - set(GROUPS)
    if unknown:
        raise AlwaysOnRefused(f"unknown group {sorted(unknown)[0]!r}")
    chosen = [e.name for e in load() if e.group not in off]
    return tuple(dict.fromkeys([*chosen, *extra]))


def description_of(skill_md: str) -> str:
    """The frontmatter ``description`` of one skill, folded to one line."""
    front = skill_md.split("---")[1]
    match = re.search(
        r"^description:\s*(?:[>|][-+]?)?\s*\n?(.*?)(?=^\S|\Z)", front, re.S | re.M
    )
    return " ".join(match.group(1).split()) if match else ""


def cost_tokens(name: str, description: str) -> int:
    """What one skill costs in an agent's context at start: name and description."""
    return math.ceil((len(name) + len(description) + FRAMING_CHARS) / CHARS_PER_TOKEN)


def total_cost(entries: Iterable[Entry], roots: Sequence[Path]) -> dict[str, int]:
    """``name -> tokens`` for each entry, read from the installed skills."""
    costs: dict[str, int] = {}
    for entry in entries:
        path = next(
            (
                Path(r) / entry.name / "SKILL.md"
                for r in roots
                if (Path(r) / entry.name / "SKILL.md").is_file()
            ),
            None,
        )
        if path is None:
            raise AlwaysOnRefused(f"SKILL_UNKNOWN: {entry.name}")
        costs[entry.name] = cost_tokens(
            entry.name, description_of(path.read_text(encoding="utf-8"))
        )
    return costs


__all__ = [
    "BUDGET_TOKENS",
    "DECLARATION",
    "GROUPS",
    "AlwaysOnRefused",
    "Entry",
    "cost_tokens",
    "description_of",
    "load",
    "names",
    "parse",
    "total_cost",
]
