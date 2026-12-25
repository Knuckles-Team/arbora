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
import re
from collections.abc import Collection, Iterator, Mapping
from typing import Any

from scion_sdk.mcp.secret_arguments import (
    SECRET_ARGUMENTS_META_KEY,
    mask_arguments,
    mask_values,
    secret_values,
)
from scion_sdk.privacy import sanitize_tool_response

from arbora.access.fixed_values import FixedValues, is_fixed
from arbora.access.rights_tools import names_whom
from arbora.access.shown_configuration import readable_parts, tool_groups
from arbora.access.shown_names import SHOWN_INSIDE, SHOWN_NAMES
from arbora.access.shown_targets import names_its_target

__all__ = [
    "declared_secret_arguments",
    "shown_arguments",
    "shown_plan_arguments",
]

NOT_SHOWN = "[NOT_SHOWN]"
#: What the connector SDK puts in the place of a secret value.
_MASK = "[REDACTED_SECRET]"
#: Most arguments one approval item lists, and the longest text it shows of one.
_MAX_SHOWN = 64
_MAX_TEXT = 500
_FLEET_CALL = "fleet.call"
_ADMIT = "fleet.server.admit"
#: Rows that stand last among their like, behind the tools that run without a question.
_EFFECTS = "effects."
#: Stands beside a call whose values the approver can not read.
_UNDECLARED = "The connector does not say which values are secret, so they are masked."
_NO_TARGET = " The target is not shown."
_UPSTREAM = "scion/upstream"
#: A tool that states its consequences, an empty list included, is built with a contract
#: that has secret arguments, so without that list it has none.
_CONSEQUENCES = "scion/consequences"


def _declaration(secret: Any, consequences: Any) -> frozenset[str] | None:
    if secret is None and isinstance(consequences, list):
        return frozenset()
    if isinstance(secret, list) and all(isinstance(p, str) and p for p in secret):
        return frozenset(secret)
    return None


def declared_secret_arguments(source: Any, *, body: bool) -> frozenset[str] | None:
    """The secret argument paths a tool declares, or ``None`` when it says nothing usable.

    ``source`` is the ``body`` of the tool in the accepted pack, or the ``meta`` of the
    live tool. A tool that a connector only passes on declares nothing here.
    """
    if not isinstance(source, Mapping) or _UPSTREAM in source:
        return None
    if body:
        return _declaration(source.get("secret_arguments"), source.get("consequences"))
    return _declaration(
        source.get(SECRET_ARGUMENTS_META_KEY), source.get(_CONSEQUENCES)
    )


def shown_arguments(
    arguments: Mapping[str, Any], secret_paths: Collection[str] = ()
) -> dict[str, Any]:
    """``arguments`` with every secret value masked and every name kept."""
    secrets = secret_values(arguments, secret_paths)
    # By place first: a declared yes or no has no text that could be found again.
    masked = mask_values(mask_arguments(arguments, secret_paths, secrets), secrets)
    return dict(sanitize_tool_response(masked))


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


def _with_kinds(given: Any, shown: Any) -> Any:
    """``shown`` with the kind of value beside each mask.

    The connector says which values are secret. The kind lets an approver notice a masked
    value that can be no credential, such as a yes or no or a list of recipients.
    """
    if shown == _MASK:
        return f"{_MASK} {_kind(given)}"
    if isinstance(given, Mapping) and isinstance(shown, Mapping):
        return {k: _with_kinds(given.get(k, ""), v) for k, v in shown.items()}
    if isinstance(given, list | tuple) and isinstance(shown, list | tuple):
        return [_with_kinds(g, s) for g, s in zip(given, shown, strict=False)]
    return shown


def _part(name: str) -> str:
    """One name of a path; quoted when it could be read as another path, or as none."""
    return name if name and not set(name) & set('."[]') else json.dumps(name)


def _leaves(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, Mapping) and value:
        for name, item in value.items():
            part = _part(str(name))
            yield from _leaves(item, f"{path}.{part}" if path else part)
    elif isinstance(value, list | tuple) and value:
        for index, item in enumerate(value):
            yield from _leaves(item, f"{path}[{index}]")
    else:
        yield path, value


def _bounded(value: Any) -> Any:
    if not isinstance(value, str) or len(value) <= _MAX_TEXT:
        return value
    return f"{value[:_MAX_TEXT]} [{len(value) - _MAX_TEXT} more characters not shown]"


def _note(target_shown: bool) -> str:
    return _UNDECLARED if target_shown else _UNDECLARED + _NO_TARGET


def _whom(tool: str, given: Mapping[str, Any]) -> dict[str, Any]:
    """Who gets what by a tool that changes rights; a credential's name masks a value."""
    read = _leaves(shown_arguments(given)) if given else ()
    return {name: value for name, value in read if names_whom(tool, name, value)}


def _by_schema(given: Mapping[str, Any], fixed: FixedValues) -> dict[str, Any]:
    """The values that the tool's schema fixes; each other one is masked."""
    plain = {k: v for k, v in given.items() if is_fixed(k, v, fixed)}
    rest = {k: v for k, v in given.items() if k not in plain}
    rows = dict(_leaves(shown_arguments(plain))) if plain else {}
    return rows | {name: NOT_SHOWN for name, _ in (_leaves(rest) if rest else ())}


def _undeclared_values(
    tool: str, given: Mapping[str, Any], fixed: FixedValues
) -> dict[str, Any]:
    """The arguments of a tool that does not say which of its values are secret.

    The values that its schema fixes can be read, and who gets which right by a listed
    tool. A credential's name still masks one.
    """
    whom = _whom(tool, given)
    rows = _by_schema(given, fixed) | whom
    note = {"note": _note(bool(whom) or names_its_target(tool))}
    said = note if NOT_SHOWN in rows.values() else {}
    return said | {f"arguments.{name}": value for name, value in rows.items()}


def _call_values(
    params: Mapping[str, Any],
    secret_paths: Collection[str] | None,
    fixed: FixedValues,
) -> dict[str, Any]:
    """What an approver may read of a connector call; the rest is listed by name only."""
    plain = {name: params.get(name) for name in ("server", "tool")}
    given = params.get("arguments")
    if not isinstance(given, Mapping):
        return plain
    if not given:
        return plain | {"arguments": {}}
    if secret_paths is None:
        return plain | _undeclared_values(str(plain["tool"]), given, fixed)
    values = _leaves(_with_kinds(given, shown_arguments(given, secret_paths)))
    return plain | {f"arguments.{name}": value for name, value in values}


def _own_values(op_id: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """What an approver may read of one of arbora's own operations."""
    names = SHOWN_NAMES.get(op_id, frozenset())
    given = {name: params[name] for name in names if name in params}
    plain = dict(_leaves(shown_arguments(given))) if given else {}
    return plain | _configured_values(op_id, params)


def _admitted(op_id: str, params: Mapping[str, Any]) -> dict[str, Any]:
    return tool_groups(params) if op_id == _ADMIT else {}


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
    return dict(_leaves({name: parts} if name else parts))


def _root(path: str) -> str:
    """The argument a shown path belongs to."""
    return re.split(r"[.\[]", path, maxsplit=1)[0]


def _says_whom(row: tuple[str, Any], tool: str) -> bool:
    """Whether a row can be read and says who gets which right on what."""
    return row[1] != NOT_SHOWN and names_whom(tool, *row)


def _place(row: tuple[str, Any], tool: str) -> tuple[bool, bool, bool, bool, bool, str]:
    """Where a row stands; the order of the arguments in the request does not count.

    The text is bounded, so who gets which right comes first, then a value that can be
    read, before a list and before a hidden one: no number of further arguments can push
    it out.
    """
    name, value = row
    return (
        name not in ("server", "tool", "note"),
        not _says_whom(row, tool),
        value == NOT_SHOWN,
        "[" in name,
        name.startswith(_EFFECTS),
        name,
    )


def _hidden_names(params: Mapping[str, Any], shown: Collection[str]) -> list[str]:
    """The parameters that an approver is told of by their name only."""
    hidden = {name: value for name, value in params.items() if name not in shown}
    return [name for name, _ in _leaves(hidden)] if hidden else []


def _given_ones(params: Mapping[str, Any]) -> dict[str, Any]:
    """The parameters of a connector call without its empty options, which nobody gave."""
    return {name: value for name, value in params.items() if value is not None}


def shown_plan_arguments(
    op_id: str,
    params: Mapping[str, Any],
    secret_paths: Collection[str] | None,
    fixed: FixedValues = frozenset(),
) -> str:
    """The arguments of one plan as text: each name, and the value where it may be shown.

    A connector call shows its server and tool, and its other values when the tool's
    declaration was read; without one only the values that the tool's schema fixes. An operation of arbora shows the values of the closed lists
    ``SHOWN_NAMES`` and ``SHOWN_INSIDE``; of everything else the approver reads the name and that it is hidden.
    """
    called = op_id == _FLEET_CALL
    plain = (
        _call_values(params, secret_paths, fixed)
        if called
        else _own_values(op_id, params)
    )
    rows = [(name, _bounded(value)) for name, value in plain.items()]
    shown = {_root(name) for name in plain}
    given = _given_ones(params) if called else params
    rows += [(name, NOT_SHOWN) for name in _hidden_names(given, shown)]
    tool = str(params.get("tool"))
    rows.sort(key=lambda row: _place(row, tool))
    listed = dict(rows[:_MAX_SHOWN])
    if len(rows) > _MAX_SHOWN:
        listed["..."] = f"{len(rows) - _MAX_SHOWN} more"
    return json.dumps(listed, ensure_ascii=False, default=str)
