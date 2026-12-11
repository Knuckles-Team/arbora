"""Schema-generated tool options (ARBORA-CATALOG-PROJECTION-R008.3).

A mounted tool file is an executable launcher:
``exec arbora tools exec --expect-fingerprint <fingerprint> <path> "$@"``.
:func:`tool_launcher` mints those bytes; :func:`tool_arguments` builds the one
arguments object a launcher invocation passes to ``fleet.call``.

The option grammar is one named option per schema property, typed by its JSON
type: string, integer, number, enum choices, boolean as ``--x``/``--no-x``,
array as repeated values, other types as JSON. ``--help`` prints the property
descriptions and the required set; ``--json '<arguments>'`` passes the raw
arguments object instead. A missing required property, an unknown option or
``--json`` with named options refuse as a usage error with no call. A
property named ``help`` or ``json`` is reachable only through ``--json``.
"""

from __future__ import annotations

import argparse
import json
import shlex
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["ToolHelpRequested", "ToolRefused", "tool_arguments", "tool_launcher"]

#: The option names a schema property never owns (R008.3): they are reachable
#: only through ``--json``.
_RESERVED = frozenset({"help", "json"})


class ToolRefused(Exception):
    """A usage refusal of one ``arbora tools exec`` invocation (R008.3).

    The invocation exits with the usage code and makes no served call.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class ToolHelpRequested(Exception):
    """``--help``: the property descriptions and the required set, no call."""

    def __init__(self, text: str) -> None:
        self.text = text
        super().__init__(text)


def tool_launcher(namespace_path: str, fingerprint: str | None) -> str:
    """The executable launcher bytes of one tool file (R008.3).

    ``namespace_path`` is the raw ``<member>/<kind>/<name>`` path of the tool;
    ``fingerprint`` is its served schema fingerprint when the item carries
    one, pinned so a changed schema refuses before any call.
    """
    quoted_path = shlex.quote(namespace_path)
    if fingerprint:
        return (
            "#!/bin/sh\n"
            f"exec arbora tools exec --expect-fingerprint "
            f'{shlex.quote(str(fingerprint))} {quoted_path} "$@"\n'
        )
    return f'#!/bin/sh\nexec arbora tools exec {quoted_path} "$@"\n'


def _properties(schema: Any) -> list[tuple[str, Mapping[str, Any]]]:
    """The schema's properties in declaration order."""
    if not isinstance(schema, Mapping):
        return []
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return []
    return [
        (str(name), prop)
        for name, prop in properties.items()
        if isinstance(prop, Mapping) and str(name) not in _RESERVED
    ]


def _required(schema: Any) -> list[str]:
    """The schema's required property names."""
    if not isinstance(schema, Mapping):
        return []
    required = schema.get("required")
    if not isinstance(required, list):
        return []
    return [str(name) for name in required if str(name) not in _RESERVED]


def _json_value(text: str) -> Any:
    """One ``--x <json>`` value: other types arrive as JSON (R008.3)."""
    return json.loads(text)


def _scalar_type(prop: Mapping[str, Any]) -> Any:
    """The argparse type callable of one non-boolean, non-array property."""
    type_name = str(prop.get("type") or "")
    if type_name == "string":
        return str
    if type_name == "integer":
        return int
    if type_name == "number":
        return float
    return _json_value


def _item_type(prop: Mapping[str, Any]) -> Any:
    """The value type of one repeated array option."""
    items = prop.get("items")
    return _scalar_type(items) if isinstance(items, Mapping) else str


def _type_name(prop: Mapping[str, Any]) -> str:
    """The JSON type name of one property, for the help text."""
    type_name = str(prop.get("type") or "")
    if type_name == "boolean":
        return "boolean (--x/--no-x)"
    if type_name == "array":
        return "array (repeated)"
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        return f"{type_name or 'string'} choices: {', '.join(str(choice) for choice in enum)}"
    return type_name or "json"


def _parser(
    properties: Sequence[tuple[str, Mapping[str, Any]]],
) -> argparse.ArgumentParser:
    """The dynamic option parser: one named option per schema property."""
    parser = argparse.ArgumentParser(
        prog="arbora tools exec", description="Run one catalog tool"
    )
    for name, prop in properties:
        type_name = str(prop.get("type") or "")
        description = str(prop.get("description") or "")
        if type_name == "boolean":
            parser.add_argument(
                f"--{name}",
                dest=name,
                action="store_true",
                default=None,
                help=description,
            )
            parser.add_argument(
                f"--no-{name}",
                dest=name,
                action="store_false",
                default=None,
                help=description,
            )
        elif type_name == "array":
            parser.add_argument(
                f"--{name}",
                dest=name,
                action="append",
                default=None,
                type=_item_type(prop),
                metavar="<value>",
                help=description,
            )
        elif (
            type_name == "string"
            and isinstance(prop.get("enum"), list)
            and prop["enum"]
        ):
            parser.add_argument(
                f"--{name}",
                dest=name,
                default=None,
                choices=[str(choice) for choice in prop["enum"]],
                help=description,
            )
        else:
            parser.add_argument(
                f"--{name}",
                dest=name,
                default=None,
                type=_scalar_type(prop),
                help=description,
            )
    return parser


def _help_text(
    properties: Sequence[tuple[str, Mapping[str, Any]]], required: Sequence[str]
) -> str:
    """The ``--help`` text: the property descriptions and the required set."""
    lines = [
        "usage: arbora tools exec <path> [options]",
        "",
        "options:",
    ]
    for name, prop in properties:
        line = f"  --{name} ({_type_name(prop)})"
        description = str(prop.get("description") or "")
        if description:
            line = f"{line} - {description}"
        if name in required:
            line = f"{line} [required]"
        lines.append(line)
    lines.append("")
    lines.append(
        f"required properties: {', '.join(required) if required else '(none)'}"
    )
    lines.append(
        "--json '<arguments>' passes the raw arguments object instead;"
        " properties named help or json are reachable only through --json"
    )
    return "\n".join(lines)


def tool_arguments(schema: Any, argv: Sequence[str]) -> dict[str, Any]:
    """The arguments object one ``arbora tools exec`` invocation builds.

    ``schema`` is the tool's served input schema and ``argv`` the arguments
    after the tool path. The reserved tokens ``--help`` and ``--json`` are
    taken before the schema options are parsed, so a property can never
    shadow them; every other token is one schema option, and an unknown
    option, a missing required property or ``--json`` with named options
    refuses as a usage error with no call.
    """
    tokens = list(argv)
    if "--help" in tokens:
        raise ToolHelpRequested(_help_text(_properties(schema), _required(schema)))
    tokens, json_text = _take_json(tokens)
    properties = _properties(schema)
    namespace = _parser(properties).parse_args(tokens)
    if json_text is not None:
        return _json_arguments(json_text, properties, namespace)
    return _named_arguments(properties, _required(schema), namespace)


def _take_json(tokens: list[str]) -> tuple[list[str], str | None]:
    """Split ``--json <text>`` off the tokens; it is never a schema option."""
    if "--json" not in tokens:
        return tokens, None
    index = tokens.index("--json")
    if index + 1 >= len(tokens):
        raise ToolRefused("--json needs the arguments as a JSON object")
    return tokens[:index] + tokens[index + 2 :], tokens[index + 1]


def _json_arguments(
    json_text: str,
    properties: Sequence[tuple[str, Mapping[str, Any]]],
    namespace: argparse.Namespace,
) -> dict[str, Any]:
    """The raw arguments object ``--json`` answers, refusals included."""
    named = any(getattr(namespace, name, None) is not None for name, _ in properties)
    if named:
        raise ToolRefused("--json cannot be combined with named options")
    try:
        raw = json.loads(json_text)
    except ValueError:
        raise ToolRefused("--json must be a JSON object") from None
    if not isinstance(raw, dict):
        raise ToolRefused("--json must be a JSON object")
    return raw


def _named_arguments(
    properties: Sequence[tuple[str, Mapping[str, Any]]],
    required: Sequence[str],
    namespace: argparse.Namespace,
) -> dict[str, Any]:
    """The arguments object the named options answer, required included."""
    missing = [
        name
        for name in required
        if name not in _RESERVED and getattr(namespace, name, None) is None
    ]
    if missing:
        raise ToolRefused(f"missing required property: {missing[0]}")
    arguments: dict[str, Any] = {}
    for name, _ in properties:
        value = getattr(namespace, name, None)
        if value is not None:
            arguments[name] = value
    return arguments
