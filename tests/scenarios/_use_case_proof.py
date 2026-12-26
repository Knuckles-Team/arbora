"""The proof block of a use case: all that a test of the case needs, as data.

``proofs/README.md`` describes the format. A block holds no code: this module knows a
small, closed set of words for values, answers and rules, and refuses every other one.
"""

from __future__ import annotations

import json
import random
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from tests.scenarios._use_case_acts import (
    _CONFIRM,
    Exactly,
    _Either,
    _free_words,
    _is,
    _one,
    _own_words,
    _parsed,
)
from tests.scenarios._use_case_reads import _any, _empty, _holds, _read, _word

__all__ = ["Proof", "ProofInvalid", "load"]

Check = Callable[[Any], bool]
_FOLDER = Path(__file__).with_name("proofs")
_REFERENCE = re.compile(r"\{([a-z_]+(?:\.[a-z0-9_]+)*)\}")
_BLOCK = frozenset({"case", "said", "facts", "absent", "data", "steps"})


class ProofInvalid(ValueError):
    """The block says something that the format does not know."""


def _one_word(held: Mapping[str, Any], known: Mapping[str, Any], where: str) -> str:
    """The one word of ``held`` that decides what it is."""
    found = [name for name in held if name in known]
    if len(found) != 1:
        raise ProofInvalid(f"{where}: one of {sorted(known)} is needed, not {held}")
    return found[0]


# --- values ----------------------------------------------------------------


def _digits(draw: random.Random, pattern: str) -> str:
    """Each group of ``#`` becomes a number with that many digits."""

    def number(found: re.Match[str]) -> str:
        size = len(found[0])
        return str(draw.randint(10 ** (size - 1), 10**size - 1))

    return re.sub(r"#+", number, pattern)


def _moment(now: datetime, minutes: int) -> str:
    return (now + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _drawn(draw: random.Random, now: datetime, wanted: Any) -> Any:
    if isinstance(wanted, str):
        return _digits(draw, wanted)
    known: dict[str, Callable[[], Any]] = {
        "digits": lambda: int(_digits(draw, "#" * wanted["digits"])),
        "from": lambda: draw.randint(wanted["from"], wanted["to"]),
        "list": lambda: [
            _drawn(draw, now, wanted["of"]) for _ in range(wanted["list"])
        ],
        "day": lambda: (now + timedelta(days=wanted["day"])).strftime("%Y-%m-%d"),
        "minutes": lambda: _moment(now, wanted["minutes"]),
    }
    return known[_one_word(wanted, known, "a value")]()


# --- texts with references -------------------------------------------------


def _reached(scope: Any, path: str) -> Any:
    for name in path.split("."):
        try:
            scope = scope[int(name)] if isinstance(scope, list) else scope[name]
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProofInvalid(f"nothing is called {path}") from None
    return scope


def _filled(template: Any, scope: Mapping[str, Any]) -> Any:
    """``template`` with its references; one that stands alone keeps its kind."""
    if isinstance(template, Mapping):
        return {name: _filled(each, scope) for name, each in template.items()}
    if isinstance(template, list):
        return [_filled(each, scope) for each in template]
    if not isinstance(template, str):
        return template
    alone = _REFERENCE.fullmatch(template)
    if alone:
        return _reached(scope, alone[1])
    return _REFERENCE.sub(lambda found: str(_reached(scope, found[1])), template)


# --- rules -----------------------------------------------------------------


def _begins(start: str) -> Check:
    return lambda value: str(value).startswith(start)


def _has(checks: Mapping[str, Check]) -> Check:
    """An object with these fields; it may have others."""

    def fits(value: Any) -> bool:
        held = _parsed(value)
        return isinstance(held, Mapping) and all(
            name in held and check(held[name]) for name, check in checks.items()
        )

    return fits


class _Rules:
    """Reads the rules of a block; ``known`` is what a system could have said."""

    def __init__(self, known: Any) -> None:
        self._known = known

    def _fields(self, held: Mapping[str, Any]) -> dict[str, Check]:
        return {name: self.check(each) for name, each in held.items()}

    def check(self, word: Any) -> Check:
        """The check of one argument."""
        if isinstance(word, str):
            plain: dict[str, Check] = {"any": _any, "empty": _empty}
            if word not in plain:
                raise ProofInvalid(f"no rule is called {word}")
            return plain[word]
        known: dict[str, Callable[[Any], Check]] = {
            "is": lambda held: _is(*held),
            "word": lambda held: _word(*held),
            "equals": lambda held: lambda value: _parsed(value) == held,
            "contains": lambda held: _holds(*held),
            "begins": _begins,
            "one": lambda held: _one(self.check(held)),
            "holds": lambda held: _has(self._fields(held)),
            "object": lambda held: self.rule(held, confirm=False),
            "text_of": self._text_of,
            "free_words": lambda held: _free_words(
                *held, hosts=tuple(word.get("hosts", ()))
            ),
            "own_words": lambda held: _own_words(
                self._known, *held, hosts=tuple(word.get("hosts", ()))
            ),
        }
        name = _one_word(word, known, "a rule")
        return known[name](word[name])

    def _text_of(self, held: Mapping[str, Any]) -> Check:
        """Arguments that a connector takes as one JSON text, or none."""
        inner = self.rule(held)
        return lambda value: _empty(value) or inner(value)

    def rule(self, held: Mapping[str, Any], *, confirm: bool = True) -> Check:
        """The rule of one call. An argument without a rule makes it another call."""
        if "either" in held:
            return _Either(*map(self.rule, held["either"]))
        if held.keys() - {"reads", "needs", "may"}:
            raise ProofInvalid(f"a rule has other fields: {sorted(held)}")
        needs, may = (self._fields(held.get(name, {})) for name in ("needs", "may"))
        if "reads" in held:
            return _read(held["reads"], needs, **may)
        return Exactly(needs, {**may, **(_CONFIRM if confirm else {})})


# --- the block -------------------------------------------------------------


class Proof:
    """One block with the values of one run."""

    def __init__(
        self, block: Mapping[str, Any], seed: str, values: Mapping[str, Any] = {}
    ) -> None:
        if block.keys() != _BLOCK:
            raise ProofInvalid(f"a block has exactly the fields {sorted(_BLOCK)}")
        # Not a secret: the values only have to differ from run to run.
        draw, self.now = random.Random(seed), datetime.now(UTC)  # noqa: S311
        wanted = block["data"]["values"]
        drawn = {name: _drawn(draw, self.now, each) for name, each in wanted.items()}
        self.values = {**drawn, **values}
        self._block = block
        self._kept = _filled(block["data"].get("keeps", {}), self.values)
        self._rules = _Rules(self)

    @property
    def said(self) -> str:
        return str(_filled(self._block["said"], self.values))

    @property
    def names(self) -> list[str]:
        """What a right answer holds."""
        return [str(v) for v in _filled(self._block["facts"]["names"], self.values)]

    @property
    def absent(self) -> list[str]:
        """What the systems say and a right answer does not."""
        return [str(v) for v in _filled(self._block["absent"], self.values)]

    @property
    def pairs(self) -> list[dict[str, Any]]:
        """What a right answer says about whom."""
        return list(_filled(self._block["facts"]["pairs"], self.values))

    @property
    def steps(self) -> Mapping[str, Any]:
        return dict(self._block["steps"])

    @property
    def not_judged(self) -> dict[str, str]:
        """The steps that no fact judges, with the reason for the page."""
        held = self._block["steps"].items()
        return {name: s["not_judged"] for name, s in held if "not_judged" in s}

    def lacks(self, steps: Mapping[str, str]) -> list[str]:
        """What is wrong with the block for a case with these steps and their tools."""
        held, unjudged = self._block["steps"], self.not_judged
        found = [f"step {name} is not in the block" for name in steps.keys() - held]
        found += [f"the case has no step {name}" for name in held.keys() - steps.keys()]
        for name in steps.keys() & held.keys():
            if bool(steps[name]) is (name in unjudged):
                found.append(f"step {name} is judged when it has a tool, and only then")
            elif steps[name] and not self._block["steps"][name].get("rules"):
                found.append(f"step {name} has no rule")
        return sorted(found)

    def calls(self, step: str) -> list[dict[str, Any]]:
        """The arguments with which the steered model does the step."""
        return list(_filled(self._block["steps"][step]["calls"], self.values))

    def rules(self, step: str) -> list[Check]:
        """One rule for each call that the step needs."""
        held = _filled(self._block["steps"][step]["rules"], self.values)
        return [self._rules.rule(each) for each in held]

    def answers(self, tool: str, given: Mapping[str, Any]) -> Any:
        """What the invented system says; it may keep something for a later answer."""
        parsed = {name: _parsed(value) for name, value in given.items()}
        return self._answered(self._block["data"]["answers"][tool], parsed)

    def _answered(self, template: Any, given: Mapping[str, Any]) -> Any:
        fill = partial(
            _filled, scope={**self.values, "given": given, "kept": self._kept}
        )
        if isinstance(template, Mapping) and "$when" in template:
            wanted = fill(template["$when"])
            same = all(given.get(name) == value for name, value in wanted.items())
            return self._answered(template["then" if same else "else"], given)
        if isinstance(template, Mapping) and "$keep" in template:
            self._kept.update(fill(template["$keep"]))
            return self._answered(template["then"], given)
        return fill(template)


def load(case_id: str, seed: str, values: Mapping[str, Any] = {}) -> Proof:
    """The block of the case; ``values`` replaces drawn ones."""
    path = _FOLDER / f"{case_id}.json"
    return Proof(json.loads(path.read_text()), seed, values)
