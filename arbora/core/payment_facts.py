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
#: The text of an amount that names its currency itself.
_WITH_CURRENCY = re.compile(r"\d.*(?:\b[A-Z]{3}\b|[€$£¥])|(?:\b[A-Z]{3}\b|[€$£¥]).*\d")


def holds_payment_facts(arguments: Any) -> bool:
    """Whether they hold an IBAN, or an amount and a currency."""
    told = [
        one
        for one in told_by(arguments, everything=False)
        if one.value not in (None, "")
    ]
    amounts = [one for one in told if one.key.endswith(_AMOUNTS)]
    priced = bool(amounts) and any(map(_is_currency, told))
    return priced or any(map(_names_a_currency, amounts)) or any(map(_is_account, told))


def _is_currency(told: Told) -> bool:
    """A key of a currency; ``concurrency`` ends alike and is none."""
    key = told.key.replace("concurrency", "")
    return key.startswith("currency") or key.endswith(("currency", "currencycode"))


def _names_a_currency(told: Told) -> bool:
    return _WITH_CURRENCY.search(str(told.value)) is not None


def _is_account(told: Told) -> bool:
    """An argument named after an IBAN, or a text that holds one with a right check sum."""
    if told.key.endswith("iban"):
        return True
    if not isinstance(told.value, str):
        return False
    return any(map(_checks, _IBAN.findall(normal(told.value).upper())))


def _checks(text: str) -> bool:
    """A sentence can go on behind the number, so every length that an IBAN has counts."""
    signs = text.replace(" ", "")
    return any(
        _remainder(signs[:length]) == 1 for length in range(15, min(len(signs), 34) + 1)
    )


def _remainder(iban: str) -> int:
    turned = iban[4:] + iban[:4]
    return int("".join(str(int(sign, 36)) for sign in turned)) % 97
