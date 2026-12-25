"""A closed word that another system chose, and what a new word there means (ARBORA-OPS-R905).

The engine, a connector or a provider is updated apart from arbora, so a list may hold a
state that this version does not know. Such a row stays in the list: its field says
``unknown``, and ``unknown_words`` holds the word itself when it is a short code. ``unknown``
is no other state. It never counts as allowed, paid, approved or finished, and no filter
takes it for one of the known words.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from enum import Enum
from functools import cache, lru_cache
from typing import Any, ClassVar, Final, Literal, get_args

from pydantic import BaseModel, Field, model_validator

__all__ = ["UNKNOWN", "ForeignWords", "Unknown"]

UNKNOWN: Final = "unknown"
Unknown = Literal["unknown"]
_CODE: Final = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")

logger = logging.getLogger(__name__)


def _words(annotation: Any) -> Iterator[str]:
    """Every word that a field of this type takes."""
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        yield from (str(member.value) for member in annotation)
    for part in get_args(annotation):
        if isinstance(part, str):
            yield part
        else:
            yield from _words(part)


@cache
def _known(model: type[BaseModel], field: str) -> frozenset[str]:
    return frozenset(_words(model.model_fields[field].annotation))


@lru_cache(maxsize=256)
def _note(model: str, field: str, word: str) -> None:
    """One line for each word in a process; the cache is what keeps it to one."""
    logger.warning(
        "%s.%s has a word that this version does not know: %s", model, field, word
    )


class ForeignWords(BaseModel):
    """A row of another system; a subclass names its fields in ``foreign``."""

    foreign: ClassVar[tuple[str, ...]] = ("state",)

    #: The words that this version does not know, by field; left out when there is none.
    unknown_words: dict[str, str] = Field(
        default_factory=dict, max_length=8, exclude_if=lambda words: not words
    )

    @model_validator(mode="before")
    @classmethod
    def _keep_the_row(cls, row: Any) -> Any:
        if not isinstance(row, dict):
            return row
        new = {name: row[cls._key(name, row)] for name in cls._new_words(row)}
        if not new:
            return row
        said = {
            cls.model_fields[name].alias or name: word
            for name, word in new.items()
            if _CODE.fullmatch(word)
        }
        for name in new:
            _note(
                cls.__name__,
                name,
                new[name] if _CODE.fullmatch(new[name]) else "(no short code)",
            )
        shown = {cls._key(name, row): UNKNOWN for name in new}
        return {**row, **shown, "unknown_words": said}

    @classmethod
    def _key(cls, name: str, row: dict[str, Any]) -> str:
        """The name of the field in this row: its alias or its own."""
        alias = cls.model_fields[name].alias
        return alias if alias is not None and alias in row else name

    @classmethod
    def _new_words(cls, row: dict[str, Any]) -> list[str]:
        """The foreign fields that hold a text outside their closed set."""
        held = {name: row.get(cls._key(name, row)) for name in cls.foreign}
        return [
            name
            for name, word in held.items()
            if isinstance(word, str) and word not in _known(cls, name)
        ]
