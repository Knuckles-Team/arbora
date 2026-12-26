"""The stored rules of the action policy, read in one place (ARBORA-OPS-R918.34).

A rule is a ``governance_rule`` node with the scope ``action_policy``. Everything that
decides an action reads the rules here. A store that does not answer completely, or a rule
that cannot be read, never counts as "no rule": :meth:`StoredRules.held` names what has to
wait, and it is asked before the rules are.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from arbora.core.answer_json import answer_default

if TYPE_CHECKING:
    from arbora.access.action_policy import ActionRule

__all__ = [
    "DamagedRule",
    "RULE_LABEL",
    "RULE_SCOPE",
    "StoredRules",
    "judged_rows",
    "names_action",
    "rule_effect",
    "stored_rules",
    "stored_rules_async",
]

logger = logging.getLogger(__name__)

RULE_LABEL = "governance_rule"
RULE_SCOPE = "action_policy"
#: One request reads this many rules; only a full page is followed by another request.
PAGE = 200
_QUERY = (
    f"MATCH (r:{RULE_LABEL} {{scope: '{RULE_SCOPE}'}}) WHERE r.id > $after "
    f"RETURN r ORDER BY r.id LIMIT {PAGE}"
)
#: Most rules that are read. A larger store is refused as a whole, never cut off.
_MAX_RULES = 20_000
_LOGGED = "the stored action rules cannot be read"
_UNREADABLE = (
    "The stored action rules cannot be read, so this action waits. Try again when the "
    "engine answers."
)


def names_action(kinds: str, targets: str, kind: str, target: str) -> bool:
    """Whether the patterns of a rule name an action, for sound and damaged rules alike."""
    return fnmatch.fnmatchcase(kind, kinds) and fnmatch.fnmatchcase(target, targets)


@dataclass(frozen=True, slots=True)
class DamagedRule:
    """A stored rule that cannot be applied; ``kind`` and ``target`` when legible."""

    rule_id: str
    kind: str
    target: str

    def holds(self, kind: str, target: str) -> bool:
        if not self.kind or not self.target:
            return True
        return names_action(self.kind, self.target, kind, target)


@dataclass(frozen=True, slots=True)
class StoredRules:
    """One complete reading of the stored rules."""

    #: Active and sound, highest priority first.
    rules: tuple[ActionRule, ...] = ()
    damaged: tuple[DamagedRule, ...] = ()
    #: False when the store did not answer completely.
    readable: bool = True
    #: Over the raw content of every stored row; empty when not readable.
    digest: str = ""

    @property
    def complete(self) -> bool:
        """Whether every stored rule was read and can be applied."""
        return self.readable and not self.damaged

    def held(self, kind: str, target: str) -> str:
        """Why this action must wait, in one sentence for the caller, or ``""``."""
        if not self.readable:
            return _UNREADABLE
        for rule in self.damaged:
            if rule.holds(kind, target):
                return (
                    f"The stored action rule {rule.rule_id!r} is damaged and may cover "
                    "this action. A person removes it with policy.action_rules.remove."
                )
        return ""


UNREADABLE = StoredRules(readable=False)


def _reading() -> Generator[dict[str, Any], Any, list[Mapping[str, Any]]]:
    """The requests of one reading; the caller sends each and hands the rows back."""
    found: list[Mapping[str, Any]] = []
    after = ""
    while True:
        rows = [_properties(row) for row in (yield {"after": after})]
        found += rows
        if len(rows) < PAGE:
            return found
        last = str(rows[-1]["id"])
        if last <= after or len(found) > _MAX_RULES:
            raise ValueError("the stored action rules cannot be read to their end")
        after = last


def _properties(row: Any) -> Mapping[str, Any]:
    props = row.get("r") if isinstance(row, Mapping) else None
    if not isinstance(props, Mapping) or not isinstance(props.get("id"), str):
        raise ValueError("a stored action rule has no id")
    return props


def stored_rules(engine: Any) -> StoredRules:
    """Every stored rule of the caller's tenant; it never raises.

    The process reads them: the engine hides its records from the caller, who would get an
    empty answer.
    """
    if engine is None:
        return StoredRules()
    reading = _reading()
    try:
        rows = None
        while True:
            rows = engine.process_cypher(_QUERY, reading.send(rows))
    except StopIteration as done:
        return judged_rows(done.value)
    except Exception:  # an incomplete answer is never "no rule"
        logger.warning(_LOGGED, exc_info=True)
        return UNREADABLE


async def stored_rules_async(engine: Any, *, session: Any) -> StoredRules:
    """:func:`stored_rules` on the running loop, under exactly ``session``."""
    if engine is None:
        return StoredRules()
    reading = _reading()
    try:
        rows = None
        while True:
            rows = await engine.process_cypher_async(
                _QUERY, reading.send(rows), session=session
            )
    except StopIteration as done:
        return judged_rows(done.value)
    except Exception:  # an incomplete answer is never "no rule"
        logger.warning(_LOGGED, exc_info=True)
        return UNREADABLE


def judged_rows(rows: Sequence[Mapping[str, Any]]) -> StoredRules:
    """The complete reading ``rows``: each active rule is sound or damaged."""
    rules, damaged = [], []
    for row in rows:
        if not _is_active(row):
            continue
        try:
            rules.append(sound_rule(row))
        except (RecursionError, TypeError, ValueError) as error:
            damaged.append(_damaged(row))
            logger.warning("the stored action rule %r is damaged: %s", row["id"], error)
    content = json.dumps(
        sorted(rows, key=lambda row: row["id"]), sort_keys=True, default=answer_default
    )
    return StoredRules(
        rules=tuple(sorted(rules, key=lambda rule: -rule.priority)),
        damaged=tuple(damaged),
        digest=hashlib.sha256(content.encode()).hexdigest(),
    )


def _is_active(row: Mapping[str, Any]) -> bool:
    return str(row.get("active", "true")).lower() not in {"false", "0", "no"}


def _content(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """The rule as its flat properties, with the content of ``rule_json`` on top."""
    if not row.get("rule_json"):
        return row
    inside = json.loads(row["rule_json"])
    if not isinstance(inside, dict):
        raise ValueError("rule_json holds no rule")
    return {**row, **inside}


def sound_rule(row: Mapping[str, Any]) -> ActionRule:
    """The rule in ``row``.

    Raises:
        TypeError, ValueError: the row is damaged.
    """
    from arbora.access.action_policy import coerce_stored_rule

    return coerce_stored_rule(_content(row))


def _damaged(row: Mapping[str, Any]) -> DamagedRule:
    """What of a damaged rule is still legible."""
    try:
        content = _content(row)
    except (RecursionError, TypeError, ValueError):
        # Its content may have named another target than the flat properties.
        content = {}
    kind, target = content.get("kind"), content.get("target")
    legible = isinstance(kind, str) and isinstance(target, str)
    return DamagedRule(
        rule_id=str(row["id"]),
        kind=str(kind) if legible else "",
        target=str(target) if legible else "",
    )


_VERBS = MappingProxyType(
    {
        "forbidden": "forbids",
        "approval_required": "asks a person for",
        "auto": "allows",
        "auto_notify": "allows and reports",
    }
)


#: What else limits a rule; a person who removes it reads each of these.
_MORE = ("until", "maintenance_window", "rate_limit", "blast_radius", "priority")


def _limits(content: Mapping[str, Any]) -> str:
    return "".join(
        f" Its {name} is {json.dumps(content[name], sort_keys=True, default=answer_default)}."
        for name in _MORE
        if content.get(name) not in (None, "", {}, 0)
    )


def rule_effect(row: Mapping[str, Any]) -> str:
    """What the rule in ``row`` does as far as it is legible, and what decides without it."""
    try:
        content = _content(row)
    except (RecursionError, TypeError, ValueError):
        content = {}
    verb = _VERBS.get(str(content.get("tier")), "has an unreadable effect on")
    parts = [
        repr(content[name]) if isinstance(content.get(name), str) else "unreadable"
        for name in ("kind", "target")
    ]
    active = "" if _is_active(row) else " It is switched off."
    return (
        f"This rule {verb} the action {parts[0]} for the target {parts[1]}.{active}{_limits(content)} "
        "Without it the other stored rules decide, then the rule file of this "
        "deployment, then its default."
    )
