"""The one JSON form of an answer (ARBORA-HOST-R001.8).

``json.dumps(..., default=str)`` turns every unknown object into a line of text. A caller
then gets a sentence where it expects fields, and nothing says so. An answer is written
with :func:`answer_default` instead: a known type gets its data, an unknown one an error.

A field that its class keeps out of ``repr`` holds a session, a credential or a prompt.
An object with such a field is an error too; an answer states its own public form.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime
import decimal
import enum
import json
import pathlib
import uuid
from collections.abc import Callable, Mapping, Set
from typing import Any

from pydantic import AnyUrl, BaseModel, SecretStr


def _bytes(value: Any) -> dict[str, str]:
    return {"__bytes_b64__": base64.b64encode(bytes(value)).decode("ascii")}


def _shown(value: Any, fields: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of one object by name; a hidden field is an error."""
    settings = getattr(value, "__dataclass_params__", None)
    hidden = settings is not None and not settings.repr
    if hidden or any(field.repr is False for field in fields.values()):
        raise TypeError(
            f"an answer holds a {type(value).__name__}, which keeps a field hidden"
        )
    return {name: getattr(value, name) for name in fields}


def _row(value: Any) -> dict[str, Any]:
    # The rows inside come back to ``answer_default`` one by one, each with its check.
    return _shown(value, {field.name: field for field in dataclasses.fields(value)})


def _check_inside(value: Any) -> None:
    """Refuse a hidden field anywhere inside a model, which writes itself as a whole."""
    if isinstance(value, BaseModel):
        _check_inside(_shown(value, type(value).model_fields))
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        _check_inside(_row(value))
    elif isinstance(value, Mapping):
        _check_inside(list(value.values()))
    elif isinstance(value, list | tuple | Set):
        for item in value:
            _check_inside(item)


def _model(value: BaseModel) -> Any:
    _check_inside(value)
    return value.model_dump(mode="json")


def _members(value: Any) -> list[Any]:
    return sorted(value, key=str)


def _enum(value: enum.Enum) -> Any:
    return value.value


#: The first row whose types match gives the form. ``str(SecretStr)`` is masked.
_FORMS: tuple[tuple[tuple[type, ...], Callable[[Any], Any]], ...] = (
    ((bytes, bytearray, memoryview), _bytes),
    ((BaseModel,), _model),
    ((enum.Enum,), _enum),
    ((Mapping,), dict),
    ((Set,), _members),
    ((datetime.date, datetime.time, datetime.timedelta), str),
    ((decimal.Decimal, uuid.UUID, pathlib.PurePath, AnyUrl, SecretStr), str),
)


def answer_default(value: Any) -> Any:
    """``default=`` of ``json.dumps`` for an answer; an unknown type is an error."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _row(value)
    for types, form in _FORMS:
        if isinstance(value, types):
            return form(value)
    raise TypeError(f"an answer holds a {type(value).__name__}, which has no JSON form")


def written(value: Any) -> str:
    """``value`` as JSON for what is kept or shown after the act.

    What cannot be written is named by its class: a record never fails what is done.
    """
    try:
        return json.dumps(value, default=answer_default)
    except (RecursionError, TypeError, ValueError):
        return json.dumps({"not_written": type(value).__name__})
