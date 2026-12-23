"""Who may read the records of a connected source (ARBORA-OPS-R020.6.10).

The engine shows a record without an access list to its own System identity only, and
arbora reads as the signed-in person. So arbora's sync adds the readers of the source to
each record that brings no list. A list of the source itself is never touched.

``readers`` is a list of entries as the engine holds them: ``idm:<role>`` for a role of the
identity store, ``group:<id>``, ``usr:<id>`` for a person. ``everybody`` stands alone and
means everybody who signs in to the organization. The SDK's ``CONNECTOR_READERS`` has the
same form.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused

__all__ = [
    "ADMINISTRATORS",
    "EVERYBODY",
    "ReadersOf",
    "SourceReaders",
    "administrators_only",
    "checked_readers",
    "default_readers",
    "with_readers",
]

#: The administrator role as the engine holds it.
ADMINISTRATORS = "idm:administrator"
#: The entry that opens a source to everybody who signs in.
EVERYBODY = "everybody"
#: The role that every signed-in person holds in the engine.
_PERSON = "idm:person"
_MEMBER = "_governance"
#: The engine refuses a longer list.
_MAX_READERS = 256
#: What a source calls a record that it does not leave open.
_CLOSED = frozenset({"confidential", "restricted"})
#: The engine's marking for a record whose readers are not known. Only somebody who was
#: given this marking reads it.
_QUARANTINED: Mapping[str, Any] = MappingProxyType(
    {
        "classification": "restricted",
        "access_public": False,
        "access_read_roles": [],
        "access_markings": ["connector-unconfigured-acl"],
    }
)

#: The readers of one server's sources.
ReadersOf = Callable[[str], Sequence[str]]


def checked_readers(readers: Sequence[str]) -> tuple[str, ...]:
    """``readers`` without repeats; ``ValueError`` for a list that means nothing."""
    entries = tuple(dict.fromkeys(entry.strip() for entry in readers))
    if not entries or "" in entries:
        raise ValueError("readers must name at least one reader and no blank one")
    if len(entries) > _MAX_READERS:
        raise ValueError(f"readers holds more than {_MAX_READERS} entries")
    if EVERYBODY in entries and len(entries) > 1:
        raise ValueError(f"{EVERYBODY!r} stands alone")
    return entries


def default_readers(config: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The owner of a personal credential, else the administrators; never everybody."""
    owner = str((config or {}).get("credential_owner") or "").strip()
    return (owner or ADMINISTRATORS,)


def administrators_only(_server: str) -> tuple[str, ...]:
    """The readers where no fleet is bound that could name an owner."""
    return (ADMINISTRATORS,)


class SourceReaders:
    """The readers of each server's sources, from what the running fleet knows of it.

    The host builds this before the fleet exists and binds it afterwards. A server that
    the fleet does not know has no readers, so its records are refused.
    """

    def __init__(self) -> None:
        self._config_of: Callable[[str], Mapping[str, Any] | None] = lambda _name: None

    def bind(self, config_of: Callable[[str], Mapping[str, Any] | None]) -> None:
        self._config_of = config_of

    def __call__(self, server: str) -> tuple[str, ...]:
        config = self._config_of(server)
        if config is None:
            # It may be somebody's own mailbox, so nobody is assumed.
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "source readers not known"}
            )
        return default_readers(config)


def _access(readers: Sequence[str]) -> dict[str, Any]:
    roles = [_PERSON if entry == EVERYBODY else entry for entry in readers]
    return {
        "classification": "internal",
        "access_public": False,
        "access_read_roles": roles,
        "access_markings": [],
    }


def _listed(properties: Mapping[str, Any]) -> bool:
    """Whether the source sent a list; the engine judges what it says."""
    return isinstance(properties.get(_MEMBER), Mapping)


def _closed(properties: Mapping[str, Any]) -> bool:
    """A list that cannot be read, or a record that its source calls closed."""
    stated = str(properties.get("classification") or "").strip().lower()
    return _MEMBER in properties or stated in _CLOSED


def with_readers(changes: Any, readers: Sequence[str]) -> Any:
    """``changes`` with ``readers`` on every record that brings no access list."""
    access = _access(checked_readers(readers))

    def governed(record: Any) -> Any:
        properties = record.properties
        if _listed(properties):
            return record
        member = _QUARANTINED if _closed(properties) else access
        return replace(record, properties={**properties, _MEMBER: dict(member)})

    return replace(
        changes,
        entities=tuple(governed(entity) for entity in changes.entities),
        documents=tuple(governed(document) for document in changes.documents),
        media=tuple(governed(asset) for asset in changes.media),
    )
