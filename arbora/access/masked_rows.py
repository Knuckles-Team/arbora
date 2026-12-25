"""The values of a request one by one, each masked only when a person will read it.

A request can hold more values than anybody reads. Here they are listed with their paths,
and a value is masked on its own, together with what decides about it: the names above it
and, for a ``value``, the name that stands beside it (ARBORA-OPS-R918.18).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping
from functools import partial
from itertools import filterfalse, islice
from typing import Any, NamedTuple

from scion_sdk.mcp.secret_arguments import mask_arguments, mask_values, secret_values
from scion_sdk.privacy import sanitize_tool_response

from arbora.access.inner_text import MASK, inner_secrets, without_secrets

__all__ = [
    "IN_EVERY_MASK",
    "LONGEST_READ",
    "MASK",
    "Masked",
    "Row",
    "in_free_text",
    "in_plain_signs",
    "masked",
    "path_of",
    "rows_of",
]

#: Every mask that arbora and the connector SDK write has this word.
IN_EVERY_MASK = "REDACTED"
#: So much of a long text is read for secrets; an item shows far less of it.
LONGEST_READ = 8_192
#: Ends what a cut left open, so a secret in quotes is found up to the cut.
_CLOSED = "'\"\\'\\\""
#: A call with more secret texts than this shows no value at all.
_MOST_SECRETS = 256
#: In a longer call no argument counts as an identifier; its name alone decides.
_MOST_ROWS = 1_024
#: Signs that count as printable and draw nothing: fillers, blanks and variation selectors.
_BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    "\U00013441\U00013442\U00016fe4\U0001d159\U000e0100-\U000e01ef]"
)
#: Behind an emoji it asks for the coloured picture.
_COLOUR = "\ufe0f"
_NAMING = frozenset({"name", "key", "id", "field"})
#: Stands for a name beside a value that is too long to be one.
_LONG_NAME = "password"
_LONGEST_NAME = 1_000

type Step = str | int


class Row(NamedTuple):
    """One value of a request; a whole group when a mask covers all of it."""

    name: str
    path: tuple[Any, ...]
    value: Any


def in_plain_signs(text: str) -> str:
    """``text`` with each sign written out that nobody sees or that turns the reading order."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(map(_visible, text))


def in_free_text(text: str) -> str:
    """The same for a text that names nobody: the sign that colours an emoji stays."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(map(_visible_behind, " " + text, text))


def _visible_behind(before: str, sign: str) -> str:
    coloured = sign == _COLOUR and unicodedata.category(before)[0] == "S"
    return sign if coloured else _visible(sign)


def _visible(sign: str) -> str:
    if sign.isprintable() and not _BLANK.match(sign):
        return sign
    return json.dumps(sign)[1:-1]


def _part(name: str) -> str:
    """One name of a path; quoted when it could be read as another path, or as none."""
    return name if name and not set(name) & set('."[]') else json.dumps(name)


def path_of(steps: Collection[Any]) -> str:
    """``("a", 0, "b")`` as ``a[0].b``."""
    parts = [f"[{s}]" if isinstance(s, int) else f".{_part(str(s))}" for s in steps]
    return "".join(parts).removeprefix(".")


def masked(
    arguments: Mapping[str, Any], paths: Collection[str], secrets: Collection[str]
) -> dict[str, Any]:
    """``arguments`` with the declared places, the ``secrets`` and secret names masked."""
    # By place first: a declared yes or no has no text that could be found again.
    shown = mask_values(mask_arguments(arguments, paths, secrets), secrets)
    return dict(sanitize_tool_response(shown))


def _plain(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _name_beside(value: Any) -> str:
    return value if len(value) <= _LONGEST_NAME else _LONG_NAME


def _beside(group: Mapping[Any, Any], name: Any) -> dict[Any, Any]:
    """The texts beside a ``value`` that say what it is."""
    if _plain(name) != "value":
        return {}
    return {
        key: _name_beside(item)
        for key, item in group.items()
        if isinstance(item, str) and _plain(key) in _NAMING
    }


def _alone(value: Any, path: tuple[Any, ...], leaf: Any) -> Any:
    """The structure of ``value`` with nothing in it but ``leaf`` at ``path``."""
    if not path:
        return leaf
    step, rest = path[0], path[1:]
    inner = _alone(value[step], rest, leaf)
    if not isinstance(value, Mapping):
        return [inner]
    return {step: inner, **_beside(value, step)}


def _names(path: tuple[Any, ...]) -> tuple[Any, ...]:
    """``path`` as a tool declares it: without the places in a list."""
    return tuple(step for step in path if not isinstance(step, int))


def _texts(values: Iterable[Any]) -> frozenset[str]:
    """Every single value inside ``values`` as text."""
    return frozenset(
        str(row.value) for value in values for row in rows_of({"": value}) if row.value
    )


def _is_free(value: Any, hidden: Collection[str]) -> bool:
    """Whether no hidden text is in ``value``, and ``value`` in no hidden text."""
    text = str(value)
    return not any(text in secret or secret in text for secret in hidden if text)


def _is_group(value: Any) -> bool:
    return isinstance(value, Mapping | list | tuple) and bool(value)


class Masked:
    """The arguments of one call, read once for their secrets."""

    def __init__(
        self,
        given: Mapping[str, Any],
        paths: Collection[str] = (),
        plain: Collection[str] = (),
    ) -> None:
        self._given = given
        self._paths = paths
        self._declared = {tuple(path.split(".")) for path in paths}
        inner = inner_secrets(given, self._declared)
        self._secrets = secret_values(given, paths) | inner
        #: What the tool says is an identifier; empty when none of it is in this call.
        self._plain: frozenset[tuple[str, ...]] = frozenset()
        self._plain = self._readable_names(plain)
        #: Whether arbora can say of each value what it is.
        self.readable = len(self._secrets) <= _MOST_SECRETS

    def covers(self, path: tuple[Any, ...], value: Any) -> bool:
        """Whether one mask covers the whole group at ``path``."""
        if not path or not isinstance(path[-1], str):
            return False
        names = _names(path)
        return names in self._declared or self._hides_by_name(path, value)

    def _hides_by_name(self, path: tuple[Any, ...], value: Any) -> bool:
        """The name of a group says that it is secret, or the name beside it does."""
        beside = _beside(self._group_of(path), path[-1])
        shown = sanitize_tool_response({path[-1]: _sample(value), **beside})
        return bool(shown[path[-1]] == MASK)

    def _group_of(self, path: tuple[Any, ...]) -> Any:
        group: Any = self._given
        for step in path[:-1]:
            group = group[step]
        return group

    def _start_of(self, value: Any) -> tuple[Any, int]:
        """The part of a long text that is read, and how many characters are left."""
        if not isinstance(value, str) or len(value) <= LONGEST_READ:
            return value, 0
        # The whole text first: a cut through a secret leaves a part that nothing finds.
        text = mask_values(value, self._secrets)
        if len(text) <= LONGEST_READ:
            return text, 0
        return text[:LONGEST_READ] + _CLOSED, len(text) - LONGEST_READ - len(_CLOSED)

    def _readable_names(self, plain: Collection[str]) -> frozenset[tuple[str, ...]]:
        """The ``plain`` paths whose values no other argument of this call hides.

        The same text under a name that is masked is a secret there, so it is one here
        too: else a caller could show a payee as readable that it also hides, or a key.
        """
        named = frozenset(tuple(path.split(".")) for path in plain)
        wanted = frozenset(filterfalse(self._holds_a_secret, named))
        if not wanted:
            return wanted
        rows = list(islice(rows_of(self._given, self), _MOST_ROWS + 1))
        return self._free_of(rows, wanted) if len(rows) <= _MOST_ROWS else frozenset()

    def _holds_a_secret(self, path: tuple[str, ...]) -> bool:
        """Whether the connector declares a secret at ``path`` or below it."""
        return any(secret[: len(path)] == path for secret in self._declared)

    def _free_of(
        self, rows: list[Row], wanted: Collection[tuple[str, ...]]
    ) -> frozenset[tuple[str, ...]]:
        may = partial(self._may_be_plain, wanted=wanted)
        hidden = _texts(r.value for r in filterfalse(may, rows) if self._hides(r))
        named: dict[bool, set[tuple[Any, ...]]] = {True: set(), False: set()}
        for row in filter(may, rows):
            named[_is_free(row.value, hidden)].add(_names(row.path))
        # One hidden value closes the path for every entry of a list.
        return frozenset(named[True] - named[False])

    def _may_be_plain(self, row: Row, wanted: Collection[tuple[str, ...]]) -> bool:
        """Whether the row is one named value, and no name beside it says what it is."""
        one = _names(row.path) in wanted and not _is_group(row.value)
        return one and not _beside(self._group_of(row.path), row.path[-1])

    def _hides(self, row: Row) -> bool:
        return IN_EVERY_MASK in str(self.shown(row)[1])

    def shown(self, row: Row) -> tuple[tuple[Any, ...], Any, int]:
        """The path, the masked value, and how much of a long text was not read."""
        names = _names(row.path)
        kept = without_secrets(row.value, names, self._declared, self._secrets)
        if kept == MASK:
            return row.path, MASK, 0
        return self._read(row._replace(value=kept))

    def _read(self, row: Row) -> tuple[tuple[Any, ...], Any, int]:
        """The same for a value in which no declared secret stands."""
        if self._may_be_plain(row, self._plain):
            return self._shown_plain(row)
        value, long = self._start_of(row.value)
        alone = _alone(self._given, row.path, value)
        found: Any = masked(alone, self._paths, self._secrets)
        path: list[Any] = []
        for step in row.path:
            if found == MASK:
                break
            if isinstance(found, Mapping):
                step, found = next(iter(found.items()))
            else:
                found = found[0]
            path.append(step)
        return tuple(path), found, long * (found != MASK)

    def _shown_plain(self, row: Row) -> tuple[tuple[Any, ...], Any, int]:
        """The same under a name that says nothing; what looks like a key stays masked."""
        value, long = self._start_of(row.value)
        found = masked({"text": value}, (), self._secrets)["text"]
        return row.path, found, long * (found != MASK)


def _sample(value: Any) -> Any:
    """A small value of the same kind."""
    return {"x": "x"} if isinstance(value, Mapping) else ["x"]


def rows_of(
    value: Any, whole: Masked | None = None, path: tuple[Any, ...] = (), name: str = ""
) -> Iterator[Row]:
    """Each value with its path; a group that ``whole`` masks as one is one row."""
    if not _is_group(value) or (whole is not None and whole.covers(path, value)):
        yield Row(name, path, value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            part = _part(str(key))
            here = f"{name}.{part}" if name else part
            yield from rows_of(item, whole, (*path, key), here)
    else:
        for index, item in enumerate(value):
            yield from rows_of(item, whole, (*path, index), f"{name}[{index}]")
