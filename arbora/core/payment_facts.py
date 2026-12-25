"""Whether the arguments of a call hold the facts of a payment (ARBORA-OPS-R918.72).

The names of a tool and its arguments may say nothing of money. A bank account, or an amount
together with its currency, says it by itself.
"""

from __future__ import annotations

import re
from typing import Any

from arbora.core.call_texts import Told, normal, told_by

__all__ = ["holds_payment_facts"]

#: How the name of an amount ends; the last three count its smallest part.
_AMOUNTS = ("amount", "amountcents", "amountmicros", "amountminor")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
#: The code or the sign of a currency. Looked for apart from the digit beside it: one
#: pattern for both would try each digit of a long text anew.
_CURRENCY = re.compile(r"\b[A-Z]{3}\b|[€$£¥]")
_DIGIT = re.compile(r"\d")


def holds_payment_facts(arguments: Any) -> bool:
    """Whether they hold an IBAN, or an amount and a currency."""
    told = [
        one
        for one in told_by(arguments, everything=False)
        if one.value not in (None, "")
    ]
    amounts = [one for one in told if _is_amount(one)]
    priced = bool(amounts) and any(map(_is_currency, told))
    return priced or any(map(_names_a_currency, amounts)) or any(map(_is_account, told))


def _is_amount(told: Told) -> bool:
    """An amount, or a value anywhere below one: ``{"amount": {"value": "10.00"}}``."""
    named = any(name.endswith(_AMOUNTS) for name in (told.key, *told.above))
    return named and not _is_currency(told)


def _is_currency(told: Told) -> bool:
    """A key of a currency; ``concurrency`` ends alike and is none."""
    key = told.key.replace("concurrency", "")
    return key.startswith("currency") or key.endswith(("currency", "currencycode"))


def _names_a_currency(told: Told) -> bool:
    """Whether the text of an amount names its currency itself."""
    text = str(told.value)
    return None not in (_DIGIT.search(text), _CURRENCY.search(text))


def _is_account(told: Told) -> bool:
    """An argument named after an IBAN, or a text that holds one with a right check sum."""
    if told.key.endswith("iban"):
        return True
    if not isinstance(told.value, str):
        return False
    return any(map(_adds_up, _IBAN.findall(normal(told.value).upper())))


def _adds_up(text: str) -> bool:
    """A sentence can go on behind the number, so every length that an IBAN has counts."""
    signs = [str(int(sign, 36)) for sign in text.replace(" ", "")[:34]]
    head, rest = "".join(signs[:4]), "".join(signs[4:14])
    # The sum of a longer number goes on from what the shorter one left.
    for sign in signs[14:]:
        rest = str(int(rest + sign) % 97)
        if int(rest + head) % 97 == 1:
            return True
    return False
