"""The names of the arguments that say what a payment is about (ARBORA-OPS-R918.12.4).

An approval item puts them first, and no argument named after one of them is a credential.
What a request leaves open its connector decides, so the item says that too.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping
from itertools import starmap
from typing import Any

__all__ = [
    "mixed_letters",
    "may_be_an_amount",
    "names_a_currency",
    "names_an_amount",
    "says_what_is_paid",
    "says_who_or_what",
    "side_of",
    "words_of",
]

_WHOM = "payee|recipient|receiver|beneficiary|creditor|destination|dest|iban"
_AMOUNT = "amount|price|total|sum|quantity"
#: ``total_recipients`` counts something, so a sum has to end the name.
_SUM = r"amount|price|cost|notional|(?:total|sum)(?=$|_cents$)"
_MONEY = "currency|currencies|ccy|coin|asset"
_KNOWN = (
    "account|address|wallet|target|customer|supplier|vendor|merchant"
    "|party|user|employee|email"
)
_OF_THE_PAYMENT = re.compile(rf"(?:^|_)(?:to|{_WHOM}|{_AMOUNT}|{_MONEY})(?:_|$)")
_HOW_MUCH = re.compile(rf"(?:^|_)(?:{_SUM})(?:_|$)")
_MAY_SAY_HOW_MUCH = re.compile(rf"(?:^|_)(?:{_SUM}|value|drops|credits)(?:_|$)")
_CURRENCY = re.compile(rf"(?:^|_)(?:{_MONEY})(?:_|$)")
_TO = r"^to(?:_|$)|(?:pay|payable|send|transfer|ship)_to$"
_SAYS_WHOM = re.compile(rf"(?:^|_)(?:{_WHOM}|{_KNOWN})(?:_|$)|{_TO}")
_WHO_GETS = re.compile(rf"(?:^|_)(?:{_WHOM})(?:_|$)|{_TO}")
_WHO_PAYS = re.compile(r"(?:^|_)(?:from|source|sender|payer|debit|debtor)(?:_|$)")
#: Beside a name of who pays, this alone already speaks of the other side too.
_ANY_TO = re.compile(rf"(?:^|_)(?:to|{_WHOM})(?:_|$)")
_PAYER = re.compile(r"from|source|sender|payer|debtor")
_DATE = re.compile(r"(?:^|_)(?:date|dates)(?:_|$)")
_ACCOUNT = re.compile(rf"(?:^|_)(?:{_WHOM}|{_KNOWN})(?:_|$)")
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


def _last(path: str) -> str:
    """The last name of ``path``; the place in a list is none."""
    names = [part for part in _parts(path) if part and not part.isdecimal()]
    return words_of(names[-1]) if names else ""


def _says_a_sum(words: re.Pattern[str], path: str) -> bool:
    """``amount_date`` says when."""
    return _is_said(words, path) and not _DATE.search(_last(path))


def names_an_amount(path: str) -> bool:
    """Whether ``path`` says how much, whatever stands there."""
    return _says_a_sum(_HOW_MUCH, path)


def may_be_an_amount(path: str) -> bool:
    """The same with the names that say it only when a number stands there."""
    return _says_a_sum(_MAY_SAY_HOW_MUCH, path)


def names_a_currency(path: str) -> bool:
    return _is_said(_CURRENCY, path)


def _side(words: str) -> str:
    """Which side of a payment one name speaks of; ``both`` when nobody can tell."""
    if _WHO_PAYS.search(words):
        return {True: "both", False: "paid_from"}[bool(_ANY_TO.search(words))]
    return "recipient" if _WHO_GETS.search(words) else ""


def _takes_no_side(last: str) -> bool:
    """``to_date`` names a day, ``payee_amount`` a sum: neither says who gets it."""
    return any(words.search(last) for words in (_DATE, _HOW_MUCH, _CURRENCY))


def side_of(path: str) -> str:
    """``recipient`` or ``paid_from``, or nothing when ``path`` names neither or both.

    The innermost name that takes a side decides: ``source.payee`` gets the money and
    ``payer.account`` does not. An account that takes no side counts as the recipient.
    """
    if _takes_no_side(_last(path)):
        return ""
    names = list(map(words_of, _parts(path)))
    side = next(filter(None, map(_side, reversed(names))), "")
    account = any(map(_ACCOUNT.search, names))
    said = {
        "": account,
        "recipient": True,
        "paid_from": account or _is_payer(names),
        "both": False,
    }
    return (side or "recipient") if said[side] else ""


def _is_payer(names: list[str]) -> bool:
    return any(map(_PAYER.fullmatch, names))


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
    whom = {
        json.dumps(name, ensure_ascii=False): value
        for name, value in arguments.items()
        if _is_whom(name)
    }
    return list(filter(None, starmap(_mixed, {**target, **whom}.items())))
