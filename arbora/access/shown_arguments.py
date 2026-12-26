"""What an approver, a record or a message shows of the arguments of a request.

A secret value is masked before it is shown or stored; the digest of a request always
covers the real value, so an approval says that a value is set and not which one
(ARBORA-OPS-R918.18). The connector SDK owns the rules used here: a tool declares its
secret arguments, and a name that is a credential's name is masked without a declaration.
When no declaration can be read, every value is masked but those that the tool's input
schema fixes: an enum, a constant and a boolean (ARBORA-OPS-R918.28).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from heapq import nsmallest
from itertools import accumulate, chain, filterfalse, starmap
from types import MappingProxyType
from typing import Any

from scion_sdk.mcp.secret_arguments import (
    SECRET_ARGUMENTS_META_KEY,
    secret_values,
)

from arbora.access.fixed_values import FixedValues, is_fixed
from arbora.access.masked_rows import (
    IN_EVERY_MASK,
    LONGEST_READ,
    MASK,
    Masked,
    Row,
    in_free_text,
    in_plain_signs,
    masked,
    path_of,
    rows_of,
)
from arbora.access.payment_words import says_what_is_paid, says_who_or_what
from arbora.access.rights_tools import changes_of, names_whom
from arbora.access.shown_configuration import readable_parts, tool_groups
from arbora.access.shown_names import SHOWN_INSIDE, SHOWN_NAMES
from arbora.access.shown_targets import names_its_target
from arbora.core.answer_json import answer_default

__all__ = [
    "LEFT_OUT",
    "MOST_SHOWN",
    "PLAIN_ARGUMENTS_META_KEY",
    "declared_plain_arguments",
    "in_shown_signs",
    "declared_secret_arguments",
    "is_cut",
    "shown_arguments",
    "shown_plan_arguments",
]

NOT_SHOWN = "[NOT_SHOWN]"
#: The start of a text that is too long, and the longest name of an argument.
_START = 500


@dataclass(frozen=True, slots=True)
class _Limits:
    """Most arguments one approval item lists, and the longest text it shows of one."""

    rows: int = 64
    text: int = _START


_ORDINARY = _Limits()
#: Nobody can approve a payment of which a text is cut, so its item holds each one whole.
_OF_A_PAYMENT = _Limits(rows=256, text=LONGEST_READ)
#: What the item of a payment may hold, in bytes as the engine stores it: its record takes
#: 64 KiB with everything else in it. An own operation also stores its sealed arguments.
MOST_SHOWN = 48 * 1024
_MOST_SHOWN_OWN = 16 * 1024
_CUT = " more characters not shown]"
#: So many of the longest arguments are read to name the largest one.
_MOST_TRIED = 4
_LONGEST_NAME = 80
#: Every larger whole number can be another one in a browser.
_MOST_EXACT = 2**53
#: The name under which an item says how many arguments it leaves out.
LEFT_OUT = "..."
_FLEET_CALL = "fleet.call"
_ARGUMENTS = "arguments."
_ADMIT = "fleet.server.admit"
#: What else an administrator does with a confirmation of tools.
_VISIBLE = MappingProxyType(
    {
        "visible to everybody who may use the server": (
            "the names, descriptions and parameters of the tools named here"
        )
    }
)
#: Rows that stand last among their like, behind the tools that run without a question.
_EFFECTS = "effects."
#: Stands beside a call whose values the approver can not read.
_UNDECLARED = "The connector does not say which values are secret, so they are masked."
_NO_TARGET = " The target is not shown."
_UPSTREAM = "scion/upstream"
#: A tool that states its consequences, an empty list included, is built with a contract
#: that has secret arguments, so without that list it has none.
_CONSEQUENCES = "scion/consequences"
#: The arguments that are identifiers and no secrets, whatever they are called. A tool
#: that says so is built with that contract as well.
PLAIN_ARGUMENTS_META_KEY = "scion/plainArguments"


def _paths(said: Any) -> frozenset[str] | None:
    """A declared list of argument paths, or ``None`` when it is not one."""
    if isinstance(said, list) and all(isinstance(p, str) and p for p in said):
        return frozenset(said)
    return None


def _declaration(secret: Any, consequences: Any, plain: Any) -> frozenset[str] | None:
    known = isinstance(consequences, list) or _paths(plain) is not None
    return frozenset() if secret is None and known else _paths(secret)


def declared_plain_arguments(body: Any) -> frozenset[str]:
    """The argument paths that the pack's ``body`` of a tool calls identifiers.

    They name something and hold no secret, whatever they are called
    (ARBORA-OPS-R918.18.1). A path that is also declared secret is none, and a tool that a
    connector only passes on has none.
    """
    secret = declared_secret_arguments(body, body=True)
    if secret is None:
        return frozenset()
    return (_paths(body.get("plain_arguments")) or frozenset()) - secret


def declared_secret_arguments(source: Any, *, body: bool) -> frozenset[str] | None:
    """The secret argument paths a tool declares, or ``None`` when it says nothing usable.

    ``source`` is the ``body`` of the tool in the accepted pack, or the ``meta`` of the
    live tool. A tool that a connector only passes on declares nothing here.
    """
    if not isinstance(source, Mapping) or _UPSTREAM in source:
        return None
    if body:
        return _declaration(
            source.get("secret_arguments"),
            source.get("consequences"),
            source.get("plain_arguments"),
        )
    return _declaration(
        source.get(SECRET_ARGUMENTS_META_KEY),
        source.get(_CONSEQUENCES),
        source.get(PLAIN_ARGUMENTS_META_KEY),
    )


def shown_arguments(
    arguments: Mapping[str, Any], secret_paths: Collection[str] = ()
) -> dict[str, Any]:
    """``arguments`` with every secret value masked and every name kept."""
    return masked(arguments, secret_paths, secret_values(arguments, secret_paths))


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "yes or no"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, Mapping):
        return "group of values"
    if isinstance(value, list | tuple):
        return "list"
    return "empty" if value in (None, "") else "text"


def _with_kind(given: Any, path: tuple[Any, ...], shown: Any) -> Any:
    """``shown`` with the kind of value beside a mask.

    The connector says which values are secret. The kind lets an approver notice a masked
    value that can be no credential, such as a yes or no or a list of recipients.
    """
    if shown != MASK:
        return shown
    for step in path:
        given = given[step]
    return f"{MASK} {_kind(given)}"


def shortened(text: str, longest: int = _START) -> str:
    """``text``, or its start and how many characters are missing."""
    whole = len(text) <= longest or is_cut(text)
    return text if whole else f"{text[:longest]} [{len(text) - longest}{_CUT}"


def _bounded(value: Any, longest: int) -> Any:
    if not isinstance(value, str) or len(value) <= longest:
        return value
    return _start(value)


def _start(text: str, unread: int = 0) -> str:
    """The start of ``text``, and how many characters are missing with the unread ones."""
    return f"{text[:_START]} [{len(text) - _START + unread}{_CUT}"


def is_cut(shown: Any) -> bool:
    """Whether an item leaves out a value or a part of it."""
    return isinstance(shown, str) and (shown == NOT_SHOWN or shown.endswith(_CUT))


def _note(target_shown: bool) -> str:
    return _UNDECLARED if target_shown else _UNDECLARED + _NO_TARGET


@dataclass(frozen=True, slots=True)
class _Listed:
    """One argument before it is shown. Of a long request only the first ones are."""

    name: str
    value: Any
    #: Makes the row that a person reads; ``None`` when ``value`` can stand as it is.
    show: Callable[[int], tuple[str, Any]] | None = None

    def row(self, longest: int) -> tuple[str, Any]:
        name, value = (self.name, _bounded(self.value, longest))
        if self.show is not None:
            name, value = self.show(longest)
        return in_plain_signs(_bounded(name, _START)), in_shown_signs(name, value)


def _exact(value: Any) -> Any:
    """A number that an answer can not hold, or a browser would round, as its text."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    large = isinstance(value, int) and abs(value) > _MOST_EXACT
    return str(value) if large else value


def in_shown_signs(name: str, value: Any) -> Any:
    """``value`` of the argument ``name`` without a sign that nobody sees."""
    if not isinstance(value, str):
        return _exact(value)
    # Who gets what is compared sign by sign, so there not even an emoji hides one.
    return {True: in_plain_signs, False: in_free_text}[says_who_or_what(name)](value)


def _read_row(
    given: Any, of: Masked, row: Row, prefix: str, longest: int
) -> tuple[str, Any]:
    path, shown, more = of.shown(row)
    # The mask of a key is no key of the arguments, so the kind is read by the old path.
    kept = _with_kind(given, row.path[: len(path)], shown)
    return prefix + path_of(path), _start(kept, more) if more else _bounded(
        kept, longest
    )


def _hidden(value: Any, prefix: str = "") -> Iterator[_Listed]:
    """The names of values that nobody reads."""
    for row in rows_of(value) if value else ():
        yield _Listed(prefix + row.name, NOT_SHOWN)


def _values(
    given: Mapping[str, Any],
    paths: Collection[str] = (),
    prefix: str = "",
    plain: Collection[str] = (),
) -> Iterator[_Listed]:
    """Each value of ``given``, masked where it is secret."""
    if not given:
        return
    of = Masked(given, paths, plain)
    if not of.readable:
        yield from _hidden(given, prefix)
        return
    for row in rows_of(given, of):
        yield _Listed(
            prefix + row.name, row.value, partial(_read_row, given, of, row, prefix)
        )


def _undeclared_rows(
    tool: str, given: Mapping[str, Any], fixed: FixedValues
) -> Iterator[_Listed]:
    """The arguments of a tool that does not say which of its values are secret.

    The values that its schema fixes can be read, and who gets which right by a listed
    tool. A credential's name still masks one.
    """
    plain = {k: v for k, v in given.items() if is_fixed(k, v, fixed)}
    rest = {k: v for k, v in given.items() if k not in plain}
    return chain(_values(plain, prefix=_ARGUMENTS), _without_word(tool, rest))


def _without_word(tool: str, rest: Mapping[str, Any]) -> Iterator[_Listed]:
    """The values that nobody says anything about, and the sentence that says so."""
    if changes_of(tool) is None:
        names = _hidden(rest, _ARGUMENTS)
        return chain(names, _noted(rest, names_its_target(tool)))
    return _rights(tool, rest)


def _noted(hidden: Any, target_shown: bool) -> Iterator[_Listed]:
    if hidden:
        yield _Listed("note", _note(target_shown))


def _rights(tool: str, rest: Mapping[str, Any]) -> Iterator[_Listed]:
    """The same for a tool that changes rights: who gets which right can be read."""
    of = Masked(rest)
    counted = {True: 0, False: 0}
    for row in rows_of(rest) if rest else ():
        whom = names_whom(tool, row.name, row.value)
        counted[whom] += 1
        yield {True: _shown_row, False: _hidden_row}[whom](rest, of, row)
    yield from _noted(counted[False], bool(counted[True]) or names_its_target(tool))


def _shown_row(given: Any, of: Masked, row: Row) -> _Listed:
    show = partial(_read_row, given, of, row, _ARGUMENTS)
    return _Listed(_ARGUMENTS + row.name, row.value, show)


def _hidden_row(_given: Any, _of: Masked, row: Row) -> _Listed:
    return _Listed(_ARGUMENTS + row.name, NOT_SHOWN)


@dataclass(frozen=True, slots=True)
class _Said:
    """What the called tool says about its arguments."""

    secret: Collection[str] | None
    fixed: FixedValues
    plain: Collection[str]


def _call_values(params: Mapping[str, Any], said: _Said) -> Iterator[_Listed]:
    """What an approver may read of a connector call; the rest is listed by name only."""
    for name in ("server", "tool"):
        yield _Listed(name, params.get(name))
    given = params.get("arguments")
    if not isinstance(given, Mapping):
        return
    if not given:
        yield _Listed("arguments", {})
    elif said.secret is None:
        yield from _undeclared_rows(str(params.get("tool")), given, said.fixed)
    else:
        yield from _values(given, said.secret, _ARGUMENTS, said.plain)


def _own_values(op_id: str, params: Mapping[str, Any]) -> Iterator[_Listed]:
    """What an approver may read of one of arbora's own operations."""
    configured = _configured_values(op_id, params)
    names = SHOWN_NAMES.get(op_id, frozenset())
    given = {name: params[name] for name in names if name in params}
    return chain(
        filterfalse(lambda row: row.name in configured, _values(given)),
        starmap(_Listed, configured.items()),
    )


def _admitted(op_id: str, params: Mapping[str, Any]) -> dict[str, Any]:
    return _VISIBLE | tool_groups(params) if op_id == _ADMIT else {}


def _configured_values(op_id: str, params: Mapping[str, Any]) -> dict[str, Any]:
    rows: dict[str, Any] = _admitted(op_id, params)
    given = {**params, "": params}  # the empty name: the arguments as a whole
    for name, parts in SHOWN_INSIDE.get(op_id, {}).items():
        rows |= _configuration(name, given.get(name), parts)
    return rows


def _configuration(name: str, value: Any, parts: Collection[str]) -> dict[str, Any]:
    """The rows of one argument that holds free configuration."""
    read = readable_parts(value, parts)
    if read is None:
        return {}
    shown, hidden = read
    return _rows(name, shown) | dict.fromkeys(_rows(name, hidden), NOT_SHOWN)


def _rows(name: str, parts: Mapping[str, Any]) -> dict[str, Any]:
    """One row for each value; without a name the parts are arguments themselves."""
    if not parts:
        return {}
    return _by_name(rows_of({name: parts} if name else parts))


def _by_name(rows: Iterable[Row]) -> dict[str, Any]:
    return {row.name: row.value for row in rows}


def _root(path: str) -> str:
    """The argument a shown path belongs to."""
    return re.split(r"[.\[]", path, maxsplit=1)[0]


class _Counted:
    """The rows of a request, and behind them the names of what no row speaks of."""

    def __init__(self, values: Iterable[_Listed], params: Mapping[str, Any]) -> None:
        self._values, self._params = values, params
        self.rows = 0

    def __iter__(self) -> Iterator[_Listed]:
        shown = set()
        for row in self._values:
            shown.add(_root(row.name))
            self.rows += 1
            yield row
        for row in _hidden({k: v for k, v in self._params.items() if k not in shown}):
            self.rows += 1
            yield row


def _ranked(tool: str, *, pays: bool) -> Callable[[_Listed], tuple[Any, ...]]:
    """The order for the rows of ``tool``, which is looked up once and not for each row."""
    first = {True: says_what_is_paid, False: _is_none}[pays]
    return partial(_rank, tool=tool, changes=changes_of(tool) is not None, first=first)


def _is_none(_name: str) -> bool:
    return False


def _says_whom(row: _Listed, tool: str) -> bool:
    """Whether a row can be read and says who gets which right on what."""
    return row.value != NOT_SHOWN and names_whom(tool, row.name, row.value)


def _rank(
    row: _Listed, tool: str, *, changes: bool, first: Callable[[str], bool]
) -> tuple[bool, bool, bool, bool, bool, bool, str]:
    """Where a row stands; the order of the arguments in the request does not count.

    The text is bounded, so who gets which right comes first, then a value that can be
    read, before a list and before a hidden one: no number of further arguments can push
    it out.
    """
    name, value = row.name, row.value
    return (
        name not in ("server", "tool", "note"),
        not (changes and _says_whom(row, tool)),
        not first(name),
        value == NOT_SHOWN,
        "[" in name,
        name.startswith(_EFFECTS),
        name,
    )


def _given_ones(params: Mapping[str, Any]) -> dict[str, Any]:
    """The parameters of a connector call without its empty options, which nobody gave."""
    return {name: value for name, value in params.items() if value is not None}


def shown_plan_arguments(
    op_id: str,
    params: Mapping[str, Any],
    secret_paths: Collection[str] | None,
    fixed: FixedValues = frozenset(),
    *,
    plain: Collection[str] = (),
    pays: bool = False,
) -> str:
    """The arguments of one plan as text: each name, and the value where it may be shown.

    A connector call shows its server and tool, and its other values when the tool's
    declaration was read; without one only the values that the tool's schema fixes. An operation of arbora shows the values of the closed lists
    ``SHOWN_NAMES`` and ``SHOWN_INSIDE``; of everything else the approver reads the name and that it is hidden.

    The item of a call that ``pays`` holds longer texts and more values, as long as they
    fit into the engine's record; else it is shortened like any other and says so.
    """
    said = _Said(secret_paths, fixed, plain)
    called = op_id == _FLEET_CALL
    values = _call_values(params, said) if called else _own_values(op_id, params)
    # One after the other: a list of all rows of a long request would hold up everybody.
    given = {_FLEET_CALL: _given_ones}.get(op_id, dict)(params)
    counted = _Counted(values, given)
    ranked = _ranked(str(params.get("tool")), pays=pays)
    if not pays:
        first = nsmallest(_ORDINARY.rows, counted, key=ranked)
        return _item(first, _START, counted.rows)
    first = nsmallest(_OF_A_PAYMENT.rows, counted, key=ranked)
    most = MOST_SHOWN if called else _MOST_SHOWN_OWN
    return _item_of_a_payment(first, counted.rows, most)


def _item_of_a_payment(rows: list[_Listed], counted: int, most: int) -> str:
    """The item with every text whole, or shortened when that is too much to store."""
    if _fits(rows, _OF_A_PAYMENT.text, most):
        return _item(rows, _OF_A_PAYMENT.text, counted)
    return _item(rows[: _ORDINARY.rows], _START, counted, _too_much(rows, most))


def _stored(row: tuple[str, Any]) -> int:
    """The bytes that one row takes in the engine's record, where the item is a text."""
    text = json.dumps(dict([row]), ensure_ascii=False, default=answer_default)
    return len(json.dumps(text, ensure_ascii=False).encode()) - 2


def _fits(rows: Iterable[_Listed], longest: int, most: int) -> bool:
    """Whether all ``rows`` can be stored; it reads no more of them than can be."""
    sizes = accumulate(_stored(row.row(longest)) for row in rows)
    return all(size <= most for size in sizes)


def _length(row: _Listed) -> int:
    return len(row.value) if isinstance(row.value, str) else 0


def _can_be_read(shown: tuple[str, Any]) -> bool:
    return IN_EVERY_MASK not in str(shown) and shown[1] != NOT_SHOWN


def _too_much(rows: Iterable[_Listed], most: int) -> str:
    """Why the item is shortened, with the longest argument that a person could read."""
    longest = sorted(rows, key=_length, reverse=True)[:_MOST_TRIED]
    shown = [(row.row(LONGEST_READ), _length(row)) for row in longest]
    read = [one for one in shown if _can_be_read(one[0])]
    (name, _value), size = (read or shown)[0]
    named = json.dumps(shortened(name, _LONGEST_NAME), ensure_ascii=False)
    return (
        f"more than the {most} bytes that can be shown; the largest is {named} "
        f"with {size} characters"
    )


def _left_out(left: int, why: str) -> dict[str, str]:
    """The row that says what an item does not show; no row when it shows everything."""
    said = why or f"{left} more"
    return {LEFT_OUT: said} if why or left else {}


def _item(rows: Iterable[_Listed], longest: int, counted: int, why: str = "") -> str:
    listed = dict(row.row(longest) for row in rows)
    # Two names that look the same are one row, so the other one is told as missing.
    more = _left_out(counted - len(listed), why)
    return json.dumps(listed | more, ensure_ascii=False, default=answer_default)
