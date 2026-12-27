"""What a call may show of itself in a record of a run (ARBORA-A2A-R022.5).

It is what an approver reads of the same call (:mod:`arbora.access.shown_arguments`): the
values of a tool that says which arguments are secret, the closed list of values of an
operation of arbora, and of everything else the names.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping
from functools import lru_cache
from typing import Any, NamedTuple

from scion_sdk.mcp.secret_arguments import secret_values
from scion_sdk.privacy import sanitize_tool_response

from arbora.access.inner_text import inner_of, inner_secrets
from arbora.access.masked_rows import IN_EVERY_MASK
from arbora.access.shown_arguments import NOT_SHOWN, shown_plan_arguments
from arbora.core.call_secrets import CallSecrets, current_secrets, hidden

__all__ = [
    "INTENTS",
    "NOTHING_SAID",
    "Declared",
    "DeclaredOf",
    "ShownCall",
    "learn_answer",
    "learn_call",
    "plain_answer",
    "said_of",
    "shown_call",
]

logger = logging.getLogger(__name__)

_FLEET_CALL = "fleet.call"
#: The tools of a run: each names an operation and carries its parameters.
INTENTS = frozenset({"find", "ask", "why", "write", "act", "manage"})
#: What stands beside the parameters: the words of the model and the way of the call.
_ENVELOPE = frozenset(
    {"op", "intent", "plan_ref", "require_plan", "execute", "idempotency_key"}
)
_NAMING = ("name", "key", "id", "field")
_LONGEST_NAME = 200
#: A shorter text of an answer is mostly an ordinary word, a state or a count.
_NO_WORD = 8
#: Where the protocol keeps what the connector itself said.
_CONTENT = ("text", "data", "blob", "structuredContent", "structured_content")
#: One of these stands in each answer of the protocol, in either spelling.
_PROTOCOL = frozenset({"isError", "is_error", "structuredContent", "contents"})
#: Stands for the arguments and the answer of a system that holds secrets.
_SEALED = "[NOT_SHOWN] This system holds secrets."
_MINTED = "[NOT_SHOWN] The answer holds a new secret."


class Declared(NamedTuple):
    """What a tool says about its arguments; ``secret`` is ``None`` when it says nothing."""

    secret: Collection[str] | None
    plain: Collection[str] = ()
    #: The answer holds a new secret, which is for the caller only.
    mints: bool = False
    #: The system behind the tool holds secrets, so nothing of the call is shown.
    sealed: bool = False


class ShownCall(NamedTuple):
    """The arguments of a call as a record shows them, and what it shows as the answer."""

    arguments: Any
    #: What stands in the place of the answer; empty when the answer is shown.
    instead: str = ""


NOTHING_SAID = Declared(None)
#: A server and its tool to the declaration.
DeclaredOf = Callable[[str, str], Awaitable[Declared]]


@lru_cache(maxsize=4_096)
def _names_a_secret(name: str) -> bool:
    """Whether the common rule of the connector SDK calls ``name`` a credential's name."""
    return IN_EVERY_MASK in str(sanitize_tool_response({name: "a value"})[name])


def _is_secret(group: Mapping[Any, Any], name: Any) -> bool:
    """Whether the name of a value says it is secret, or the name beside a ``value``."""
    beside = [group.get(key) for key in _NAMING] if name == "value" else []
    said = [name, *(text for text in beside if isinstance(text, str))]
    return any(_names_a_secret(str(one)[:_LONGEST_NAME]) for one in said)


def _inside(value: Any) -> Any:
    """The group or list that a text holds as JSON, else ``value``."""
    return (inner_of(value) or value) if isinstance(value, str) else value


def _by_name(given: Any, plain: Collection[str] = ()) -> Iterator[Any]:
    """The values under a name that says they are secret; ``plain`` paths are none."""
    waiting = [("", given)]
    while waiting:
        path, value = waiting.pop()
        value = _inside(value)
        if isinstance(value, list | tuple):
            waiting += [(path, item) for item in value]
        if not isinstance(value, Mapping):
            continue
        for name, item in value.items():
            here = f"{path}.{name}".removeprefix(".")
            if here not in plain and _is_secret(value, name):
                yield item
            else:
                waiting.append((here, item))


def _parts(path: str, value: Any) -> list[tuple[str, Any]]:
    """What stands inside a group or a list, each with its path."""
    if isinstance(value, Mapping):
        return [
            (f"{path}.{name}".removeprefix("."), item) for name, item in value.items()
        ]
    return [(path, item) for item in value] if isinstance(value, list | tuple) else []


def _is_text(value: Any) -> bool:
    return isinstance(value, str | int | float) and not isinstance(value, bool)


def _leaves(given: Any, plain: Collection[str] = ()) -> Iterator[str]:
    """Every text and number of ``given``, except those under a ``plain`` path."""
    waiting = [("", given)]
    while waiting:
        path, value = waiting.pop()
        waiting += _parts(path, _inside(value))
        if _is_text(value) and path not in plain:
            yield str(value)


def learn_call(
    op_id: str,
    params: Mapping[str, Any],
    said: Declared,
    secrets: CallSecrets | None = None,
) -> None:
    """Hide the secrets of this call from now on, wherever its run writes something."""
    held = current_secrets() if secrets is None else secrets
    given = params.get("arguments") if op_id == _FLEET_CALL else params
    if not isinstance(given, Mapping) or not given:
        return
    if said.sealed:
        held.learn(_leaves(given, said.plain))
    paths = said.secret or ()
    held.learn(inner_secrets(given, [tuple(path.split(".")) for path in paths]))
    held.learn(secret_values(given, paths))
    held.learn(_leaves(list(_by_name(given, said.plain))))


def _beneath(value: Any) -> list[Any]:
    """What a group of the protocol holds beside its content, or a list its items."""
    if isinstance(value, Mapping):
        return [item for name, item in value.items() if name not in _CONTENT]
    return value if isinstance(value, list) else []


def _content(dumped: Any) -> Iterator[Any]:
    """The texts and the structured part of an answer, without the words of the protocol."""
    waiting = [dumped]
    while waiting:
        value = waiting.pop()
        waiting += _beneath(value)
        if isinstance(value, Mapping):
            yield from (value[name] for name in _CONTENT if name in value)


def plain_answer(result: Any) -> Any:
    """What a connector answered, as plain groups, lists and texts."""
    if hasattr(result, "model_dump"):
        result = result.model_dump(mode="json")
    if isinstance(result, Mapping) and not _PROTOCOL.isdisjoint(result):
        return list(_content(result))
    return result


def learn_answer(answer: Any, said: Declared = NOTHING_SAID) -> None:
    """Hide what an answer holds of secrets from now on: all of it, or by its names."""
    found = (
        _leaves(answer)
        if said.sealed or said.mints
        else _leaves(list(_by_name(answer)))
    )
    current_secrets().learn(text for text in found if len(text) >= _NO_WORD)


def said_of(op: Any, resolved: Any) -> Declared:
    """What the called tool says; an operation of arbora hides by name alone."""
    if op.id != _FLEET_CALL:
        return Declared(())
    return Declared(resolved.secret_arguments, resolved.plain_arguments)


def _names(value: Any) -> Any:
    return dict.fromkeys(value, NOT_SHOWN) if isinstance(value, Mapping) else NOT_SHOWN


def _opened(arguments: Any) -> Any:
    """The arguments as the model wrote them: an object, or its JSON text."""
    if not isinstance(arguments, str):
        return {} if arguments is None else arguments
    try:
        return json.loads(arguments or "{}")
    except (ValueError, RecursionError):
        return None


async def _said(op_id: str, params: Mapping[str, Any], ask: DeclaredOf) -> Declared:
    server = params.get("server")
    if not isinstance(server, str):
        return Declared(())
    try:
        said = await ask(server, str(params.get("tool")))
        return said if op_id == _FLEET_CALL else Declared((), sealed=said.sealed)
    except Exception:
        logger.warning(
            "a declaration was not read; the event shows names", exc_info=True
        )
        return NOTHING_SAID


async def shown_call(tool: str, arguments: Any, ask: DeclaredOf) -> ShownCall:
    """The call of a run as its record shows it, and its secrets hidden from now on."""
    given = _opened(arguments)
    if not isinstance(given, Mapping) or tool not in INTENTS:
        return ShownCall(_names(given))
    op_id, params = str(given.get("op") or ""), given.get("params")
    if not isinstance(params, Mapping):
        return ShownCall(hidden(_beside(given)))
    said = await _said(op_id, params, ask)
    learn_call(op_id, params, said)
    if said.sealed:
        named = {name: params.get(name) for name in ("server", "tool")}
        sealed = {**_beside(given), "params": {**named, "arguments": _SEALED}}
        return ShownCall(sealed, _SEALED)
    text = shown_plan_arguments(op_id, params, said.secret, plain=said.plain)
    shown = {**_beside(given), "params": json.loads(text)}
    return ShownCall(hidden(shown), _MINTED if said.mints else "")


def _beside(given: Mapping[str, Any]) -> dict[str, Any]:
    """What stands beside the parameters; an unknown name shows no value."""
    return {
        name: value if name in _ENVELOPE else _names(value)
        for name, value in given.items()
    }
