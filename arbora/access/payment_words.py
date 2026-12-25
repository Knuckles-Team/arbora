"""The names of the arguments that say what a payment is about (ARBORA-OPS-R918.12.4).

An approval item puts them first, and no argument named after one of them is a credential.
What a request leaves open its connector decides, so the item says that too.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from itertools import starmap
from typing import Any

from arbora.access.masked_rows import rows_of
from arbora.core.call_texts import opened

__all__ = [
    "mixed_letters",
    "says_what_is_paid",
    "payment_line",
    "payment_of",
    "says_who_or_what",
    "words_of",
]

_WHOM = "payee|recipient|receiver|beneficiary|creditor|destination|dest|iban"
_AMOUNT = "amount|price|total|sum|quantity"
_OF_THE_PAYMENT = re.compile(
    rf"(?:^|_)(?:to|{_WHOM}|{_AMOUNT}|currency|coin|asset)(?:_|$)"
)
#: Wider lists: with one of these names the request does say it, whatever it means.
_SAYS_HOW_MUCH = re.compile(
    rf"(?:^|_)(?:{_AMOUNT}|qty|value|units|drops|notional|cost|limit|credits)(?:_|$)"
)
_SAYS_WHOM = re.compile(
    rf"(?:^|_)(?:{_WHOM}|account|address|wallet|target|customer|supplier|vendor|merchant"
    r"|party|user|employee|email)(?:_|$)|^to(?:_|$)|(?:pay|payable|send|transfer|ship)_to$"
)
_SHORT, _MOST = 80, 3
_TARGETS = frozenset({"server", "tool", "calls.server", "calls.tool"})
_parts: Callable[[str], list[str]] = re.compile(r"[.\[\]]+").split
_MIXED = "{} mixes letters of {}, and some of them look alike: compare it sign by sign."
#: The writing of these is mixed with Latin letters every day, and none looks alike.
_APART = frozenset({"CJK", "HIRAGANA", "KATAKANA", "HANGUL", "BOPOMOFO", "MODIFIER"})
#: A sign that the item wrote out because nobody sees it.
_WRITTEN_OUT = re.compile(r"\\u[0-9a-f]{4}")


def words_of(name: str) -> str:
    """``payeeToken`` as ``payee_token``."""
    apart = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return re.sub(r"[^a-z0-9]+", "_", apart.lower()).strip("_")


def says_what_is_paid(path: str) -> bool:
    """Whether a name of ``path`` is about the amount, the currency or who gets it."""
    return _OF_THE_PAYMENT.search(words_of(path)) is not None


def says_who_or_what(path: str) -> bool:
    """Whether ``path`` is about the payment or names anybody or anything as a target."""
    return any((says_what_is_paid(path), path in _TARGETS, _is_whom(path)))


def _is_said(words: re.Pattern[str], path: str) -> bool:
    return any(map(words.search, map(words_of, _parts(path))))


def _is_whom(path: str) -> bool:
    return _is_said(_SAYS_WHOM, path)


def _values(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Each value that is there with its path, also inside a JSON text."""
    rows = (
        row
        for name, value in arguments.items()
        for row in rows_of(opened(value), name=name)
    )
    return {row.name: row.value for row in rows if row.value not in (None, "", [], {})}


def payment_of(arguments: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """What arbora takes for the amount and for the recipient, by argument.

    It goes by the names. A person sees the argument, so they notice a wrong one.
    """
    values = _values(arguments)
    facts = {"amount": _SAYS_HOW_MUCH, "recipient": _SAYS_WHOM}
    return {
        fact: {name: v for name, v in values.items() if _is_said(words, name)}
        for fact, words in facts.items()
    }


def payment_line(payment: Mapping[str, Mapping[str, Any]], nothing: str) -> str:
    """``Amount: 5 (amount). Recipient: not named, shop decides.``"""
    said = {fact: _said(found) or nothing for fact, found in payment.items()}
    return " ".join(f"{fact.capitalize()}: {text}." for fact, text in said.items())


def _said(found: Mapping[str, Any]) -> str:
    shown = [f"{str(value)[:_SHORT]} ({name})" for name, value in found.items()]
    rest = [f"{len(shown) - _MOST} more"] if len(shown) > _MOST else []
    return ", ".join(shown[:_MOST] + rest)


def _scripts_of(text: str) -> list[str]:
    """The scripts of the letters of ``text`` by their Unicode names, such as LATIN."""
    letters = set(filter(str.isalpha, _WRITTEN_OUT.sub("", text)))
    names = {unicodedata.name(letter, "UNKNOWN").split()[0] for letter in letters}
    return sorted(names - _APART)


def _mixed(name: str, value: Any) -> str:
    scripts = _scripts_of(value) if isinstance(value, str) else []
    said = " and ".join(script.capitalize() for script in scripts)
    return _MIXED.format(name, said) if len(scripts) > 1 else ""


def mixed_letters(target: Mapping[str, str], arguments: Mapping[str, Any]) -> list[str]:
    """A sentence for each name of a target or a recipient that mixes two scripts.

    A Cyrillic letter in a Latin name looks like the name of somebody else.
    """
    whom = {name: value for name, value in arguments.items() if _is_whom(name)}
    return list(filter(None, starmap(_mixed, {**target, **whom}.items())))
