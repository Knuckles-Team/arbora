"""What a request names as amount, currency and recipient (ARBORA-OPS-R918.12.4).

Each value stands on its own beside the argument that holds it, and arbora writes none of
them into a sentence: a text could else say what only arbora may say. Arbora goes by the
names of the arguments, shows every one it finds and chooses none. No list of names is ever
complete, so each argument that stands in no field is named as such.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterator, Mapping
from itertools import chain
from types import MappingProxyType
from typing import Any, NamedTuple

from arbora.access.currency_codes import CURRENCY_CODES
from arbora.access.inner_text import hides_more, inner_of
from arbora.access.masked_rows import in_plain_signs, rows_of
from arbora.access.payment_words import (
    may_be_an_amount,
    names_a_currency,
    names_an_amount,
    side_of,
)
from arbora.access.shown_arguments import LEFT_OUT, shortened

__all__ = ["Found", "PaymentFields", "fields_of"]

_CODE = r"[A-Z]{3,5}"
_SIGN = r"[+\-]?"
#: Only a number, with its sign, separators and the code of a currency before or behind.
_NUMBER = re.compile(
    rf"(?:{_CODE} ?)?{_SIGN}(?:{_CODE} ?)?[0-9][0-9.,'_ ]*+(?:[eE]{_SIGN}[0-9]++)?"
    rf"(?:{_CODE})?"
)
_IS_CODE = re.compile(_CODE)
_NOT_FOUND = "none found by its name; read the arguments"
_NAMED = MappingProxyType(
    {
        "amount": "Amount",
        "currency": "Currency",
        "recipient": "Recipient",
        "paid_from": "Paid from",
    }
)
_MOST_NAMES, _LONGEST_NAME = 3, 80


class Found(NamedTuple):
    """One value, with its path and the argument of the item that it stands in."""

    path: str
    value: Any
    argument: str


class PaymentFields(NamedTuple):
    """What arbora found in one request, by field; every list may hold several."""

    amount: list[Found]
    currency: list[Found]
    recipient: list[Found]
    paid_from: list[Found]
    #: Texts that hold more values, which arbora did not read.
    not_read: list[Found]
    #: Arguments that are called an amount and hold no number.
    no_number: list[Found]
    #: Every other one. Arbora does not know what it says about the payment.
    not_assigned: list[Found]

    @property
    def arguments(self) -> set[str]:
        """The arguments of the item in which a value of a field stands."""
        return {found.argument for field in self[:-1] for found in field}

    def note(self, arguments: Mapping[str, Any], *, connector: bool) -> str:
        """How many values each field has and what was not found; never a value."""
        missing = self._missing(arguments, connector=connector)
        counts = [
            f"{said}: {self._count(field) or missing}."
            for field, said in _NAMED.items()
            if field != "paid_from" or self.paid_from
        ]
        odd = _of_each(self.no_number, _NO_NUMBER)
        more = _of_each(self.not_read, "More inside {}, not read.")
        return " ".join([*counts, *_how_many(self.not_assigned), *odd, *more])

    def _count(self, field: str) -> str:
        found = getattr(self, field)
        return f"{len(found)} named" if found else ""

    def _missing(self, arguments: Mapping[str, Any], *, connector: bool) -> str:
        if LEFT_OUT in arguments:
            return "not shown"
        if arguments:
            return _NOT_FOUND
        return "not named, the connector decides" if connector else "not named"


_NO_NUMBER = "{} is called an amount, and arbora could not read it as a number."


def _how_many(left: list[Found]) -> list[str]:
    return [f"Not assigned to a field: {len(left)}."] if left else []


def _of_each(found: list[Found], said: str) -> Iterator[str]:
    """A sentence for the first few of ``found``, each named in quotes."""
    for one in found[:_MOST_NAMES]:
        name = shortened(one.path, _LONGEST_NAME)
        yield said.format(json.dumps(name, ensure_ascii=False))
    if len(found) > _MOST_NAMES:
        yield f"The same holds for {len(found) - _MOST_NAMES} more."


def _inside(name: str, value: Any) -> tuple[list[Found], list[Found]]:
    """The values of one argument, and the texts in it that are not read."""
    inner = inner_of(value) if isinstance(value, str) else None
    rows = rows_of(value if inner is None else inner, name=name)
    found = [Found(in_plain_signs(row.name), row.value, name) for row in rows]
    closed = [one for one in found if isinstance(one.value, str) and _is_closed(one)]
    return found, closed


def _is_closed(found: Found) -> bool:
    return hides_more(found.value)


def _is_empty(value: Any) -> bool:
    return value in (None, "", [], {})


def _without_symbols(text: str) -> str:
    """``text`` without the sign of a currency, such as the one of the euro."""
    ends = "".join(sign for sign in text if unicodedata.category(sign) != "Sc")
    return ends.strip() if len(text) - len(ends) <= 1 else text


def _is_number(value: Any) -> bool:
    if isinstance(value, str):
        return _is_number_text(_without_symbols(value.strip()))
    return type(value) in (int, float)


def _is_number_text(text: str) -> bool:
    known = CURRENCY_CODES.issuperset(_IS_CODE.findall(text))
    return known and _NUMBER.fullmatch(text) is not None


def _is_no_number(found: Found) -> bool:
    """Whether a value that has to be a number is something else."""
    other = (names_a_currency(found.path), side_of(found.path), _is_number(found.value))
    return names_an_amount(found.path) and not any(other)


def _codes(amount: Found) -> Iterator[Found]:
    """The currencies that stand beside the number in an amount."""
    text = amount.value if isinstance(amount.value, str) else ""
    symbols = [sign for sign in text if unicodedata.category(sign) == "Sc"]
    for code in (*_IS_CODE.findall(text), *symbols):
        yield amount._replace(value=code)


def _readable(found: Found) -> Found:
    """The value whole when it is a number; a long text with what is missing of it."""
    if not isinstance(found.value, str):
        return found
    text = in_plain_signs(found.value)
    return found._replace(value=text if _is_number(text) else shortened(text))


def _values(read: list[tuple[list[Found], list[Found]]]) -> list[Found]:
    return [one for found, _ in read for one in found if not _is_empty(one.value)]


def _on(side: str, values: list[Found]) -> list[Found]:
    return [_readable(one) for one in values if _side_of(one) == side]


def _side_of(found: Found) -> str:
    """Yes and no is nobody."""
    return "" if isinstance(found.value, bool) else side_of(found.path)


def _rest(
    read: list[tuple[list[Found], list[Found]]], used: list[Found]
) -> list[Found]:
    """What stands in no field, also an empty value; the row about cut ones is none."""
    taken = {(one.argument, one.path) for one in used}
    every = [one for found, _ in read for one in found]
    left = [one for one in every if (one.argument, one.path) not in taken]
    return [one for one in left if one.argument != LEFT_OUT]


def _is_a_currency(found: Found) -> bool:
    return isinstance(found.value, str) and names_a_currency(found.path)


def _currencies(values: list[Found], amounts: list[Found]) -> list[Found]:
    named = [_readable(one) for one in values if _is_a_currency(one)]
    return named + [code for one in amounts for code in _codes(one)]


def fields_of(arguments: Mapping[str, Any]) -> PaymentFields:
    """What the shown ``arguments`` of a request name, also inside a JSON text."""
    read = [_inside(name, value) for name, value in arguments.items()]
    values = _values(read)
    said = [one for one in values if may_be_an_amount(one.path)]
    amounts = [one for one in said if _is_number(one.value)]
    found = PaymentFields(
        amount=amounts,
        currency=_currencies(values, amounts),
        recipient=_on("recipient", values),
        paid_from=_on("paid_from", values),
        no_number=list(filter(_is_no_number, said)),
        not_read=list(chain.from_iterable(closed for _, closed in read)),
        not_assigned=[],
    )
    return found._replace(not_assigned=_rest(read, list(chain(*found))))
