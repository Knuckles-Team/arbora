"""The values of a request one by one, each masked only when a person will read it.

A request can hold more values than anybody reads. Here they are listed with their paths,
and a value is masked on its own, together with what decides about it: the names above it
and, for a ``value``, the name that stands beside it (ARBORA-OPS-R918.18).
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterator, Mapping
from typing import Any, NamedTuple

from scion_sdk.mcp.secret_arguments import mask_arguments, mask_values, secret_values
from scion_sdk.privacy import sanitize_tool_response

__all__ = ["MASK", "Masked", "Row", "in_plain_signs", "masked", "path_of", "rows_of"]

#: What the connector SDK puts in the place of a secret value.
MASK = "[REDACTED_SECRET]"
#: So much of a long text is read for secrets; an item shows far less of it.
_READ = 8_192
#: Ends what a cut left open, so a secret in quotes is found up to the cut.
_CLOSED = "'\"\\'\\\""
#: A call with more secret texts than this shows no value at all.
_MOST_SECRETS = 256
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
    if text.isprintable():
        return text
    return "".join(
        sign if sign.isprintable() else json.dumps(sign)[1:-1] for sign in text
    )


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


def _is_group(value: Any) -> bool:
    return isinstance(value, Mapping | list | tuple) and bool(value)


class Masked:
    """The arguments of one call, read once for their secrets."""

    def __init__(self, given: Mapping[str, Any], paths: Collection[str] = ()) -> None:
        self._given = given
        self._paths = paths
        self._declared = {tuple(path.split(".")) for path in paths}
        self._secrets = secret_values(given, paths)
        #: Whether arbora can say of each value what it is.
        self.readable = len(self._secrets) <= _MOST_SECRETS

    def covers(self, path: tuple[Any, ...], value: Any) -> bool:
        """Whether one mask covers the whole group at ``path``."""
        if not path or not isinstance(path[-1], str):
            return False
        names = tuple(step for step in path if not isinstance(step, int))
        return names in self._declared or self._hides_by_name(path, value)

    def _hides_by_name(self, path: tuple[Any, ...], value: Any) -> bool:
        """The name of a group says that it is secret, or the name beside it does."""
        group = self._given
        for step in path[:-1]:
            group = group[step]
        beside = _beside(group, path[-1])
        shown = sanitize_tool_response({path[-1]: _sample(value), **beside})
        return bool(shown[path[-1]] == MASK)

    def _start_of(self, value: Any) -> tuple[Any, bool]:
        """The part of a long text that is read, and whether there is more."""
        if not isinstance(value, str) or len(value) <= _READ:
            return value, False
        # The whole text first: a cut through a secret leaves a part that nothing finds.
        text = mask_values(value, self._secrets)
        if len(text) <= _READ:
            return text, False
        return text[:_READ] + _CLOSED, True

    def shown(self, row: Row) -> tuple[tuple[Any, ...], Any, bool]:
        """The path, the masked value, and whether a part of a long text was not read."""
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
        return tuple(path), found, long and found != MASK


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
