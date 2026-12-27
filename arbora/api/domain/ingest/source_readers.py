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

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.security import anonymous

__all__ = [
    "ADMINISTRATORS",
    "EVERYBODY",
    "PERSON_ID",
    "ReadersOf",
    "SourceReaders",
    "administrators_only",
    "checked_readers",
    "default_readers",
    "entries_of",
    "for_administrators",
    "for_each_person",
    "owner_of",
    "readers_of_caller",
    "stated_in_file",
    "with_readers",
]

#: The administrator role as the engine holds it.
ADMINISTRATORS = "idm:administrator"
#: The entry that opens a source to everybody who signs in.
EVERYBODY = "everybody"
#: What the engine's id of a person starts with.
PERSON_ID = "usr:"
#: The role that every signed-in person holds in the engine.
_PERSON = "idm:person"
_MEMBER = "_governance"
#: The engine keeps at most 256 entries on a record; one is for the local user.
_MAX_READERS = 255
_ENTRY = re.compile(r"(?:idm|group|usr):\S(?:.*\S)?")
#: What a source calls a record that it does not leave open.
_CLOSED = frozenset({"confidential", "restricted"})
#: The readers of one server's sources.
ReadersOf = Callable[[str], Sequence[str]]
_Lookup = Callable[[str], Any]


def checked_readers(readers: Sequence[str]) -> tuple[str, ...]:
    """``readers`` without repeats; ``ValueError`` for a list that means nothing."""
    entries = tuple(dict.fromkeys(entry.strip() for entry in readers))
    if not entries or "" in entries:
        raise ValueError(
            f"names nobody; leave the field out or write {ADMINISTRATORS!r}"
        )
    if len(entries) > _MAX_READERS:
        raise ValueError(
            f"names more than {_MAX_READERS}, and the engine keeps no more on a record; "
            "use a group"
        )
    if EVERYBODY in entries and len(entries) > 1:
        raise ValueError(f"{EVERYBODY!r} stands alone")
    _require_known(entries)
    return entries


def _require_known(entries: Sequence[str]) -> None:
    """Each entry is ``everybody``, or one of the known prefixes with an id behind it."""
    for entry in entries:
        if entry != EVERYBODY and not _ENTRY.fullmatch(entry):
            raise ValueError(
                f"{entry!r} is none of idm:<role>, group:<id>, usr:<id> and {EVERYBODY}"
            )


def entries_of(caller: Any) -> frozenset[str]:
    """The entries of a list of readers that name this caller.

    The roles and groups are those of the engine's directory, read for this request.
    """
    actor = getattr(getattr(caller, "session", None), "actor", None)
    roles = getattr(actor, "roles", None) or ()
    groups = getattr(actor, "groups", None) or ()
    people = {EVERYBODY} if getattr(actor, "person_id", "") else set()
    return frozenset(
        {
            str(getattr(caller, "principal", "")),
            *people,
            *(f"idm:{role}" for role in roles),
            *(f"group:{group}" for group in groups),
        }
    )


def owner_of(config: Mapping[str, Any] | None) -> str:
    """The person whose own login a server uses, or nobody.

    Only a person counts (``usr:``). Who registered a server owns nothing: a registration
    uses the login that the installation gives it.
    """
    owner = _credential_owner(config)
    return owner if owner.startswith(PERSON_ID) else ""


def _credential_owner(config: Mapping[str, Any] | None) -> str:
    return str((config or {}).get("credential_owner") or "").strip()


def stated_in_file(config: Mapping[str, Any] | None, field: str) -> tuple[str, ...]:
    """The readers or the writers that the fleet file names; the file is the last word."""
    return tuple((config or {}).get(field) or ())


def default_readers(
    config: Mapping[str, Any] | None, registration: Any = None, field: str = "readers"
) -> tuple[str, ...]:
    """The readers somebody set, else the owner, else the administrators; never everybody.

    ``field`` is ``writers`` for who may change something there. A credential whose owner
    is no person of the engine would close the records to all people, so it refuses until
    the entry in the fleet file is put right.
    """
    chosen = stated_in_file(config, field) or getattr(registration, field, ())
    return tuple(chosen) or (_proven_owner(config) or ADMINISTRATORS,)


def _proven_owner(config: Mapping[str, Any] | None) -> str:
    owner = owner_of(config)
    if not owner and _credential_owner(config):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "credential_owner is not a person's id"}
        )
    return owner


def readers_of_caller(caller: Any) -> tuple[str, ...]:
    """The readers of what one caller brings in: that person, else the administrators."""
    principal = str(getattr(caller, "principal", "") or "")
    return (principal if principal.startswith(PERSON_ID) else ADMINISTRATORS,)


def administrators_only(_server: str) -> tuple[str, ...]:
    """The readers where no fleet is bound that could name an owner."""
    return (ADMINISTRATORS,)


def _nothing(_name: str) -> None:
    """What an unbound lookup knows."""


def for_each_person(_server: Any) -> bool:
    """Until the fleet is bound, no server is known to answer everybody alike."""
    return True


class SourceReaders:
    """The readers of each server's sources, from what the running fleet knows of it.

    The host builds this before the fleet exists and binds it afterwards. A server that
    the fleet does not know has no readers, so its records are refused.
    """

    def __init__(self) -> None:
        self._config_of: _Lookup = _nothing
        self._registration_of: _Lookup = _nothing
        self._per_person: Callable[[Any], bool] = for_each_person

    def bind(
        self,
        config_of: _Lookup,
        registration_of: _Lookup = _nothing,
        per_person: Callable[[Any], bool] = for_each_person,
    ) -> None:
        self._config_of = config_of
        self._registration_of = registration_of
        self._per_person = per_person

    def per_person(self, server: str) -> bool:
        """Whether the server answers each person with what that person may see there."""
        return self._per_person(self._config_of(server))

    def is_shared(self, server: str) -> bool:
        """Whether a known server is called with one login for everybody."""
        config = self._config_of(server)
        if config is None:
            return self._registration_of(server) is not None
        return not self._per_person(config)

    def __call__(self, server: str) -> tuple[str, ...]:
        return self.of(server, self._registration_of(server))

    def writers(self, server: str) -> tuple[str, ...]:
        """Who may change something at the server (ARBORA-IDENTITY-R047)."""
        return self.of(server, self._registration_of(server), "writers")

    def is_chosen(self, server: str) -> bool:
        """Whether somebody named the readers, or the server belongs to a person."""
        registration = self._registration_of(server)
        set_later = bool(getattr(registration, "readers", ()))
        return any(
            (set_later, self.in_file(server, "readers"), bool(self.owner(server)))
        )

    def in_file(self, server: str, field: str) -> bool:
        """Whether the fleet file names the ``field`` of this server."""
        return bool(stated_in_file(self._config_of(server), field))

    def of(
        self, server: str, registration: Any, field: str = "readers"
    ) -> tuple[str, ...]:
        """The readers under ``registration``, a record that was just read."""
        config = self._config_of(server)
        if (config, registration) == (None, None):
            # It may be somebody's own mailbox, so nobody is assumed.
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "source readers not known"}
            )
        return default_readers(config, registration, field)

    def owner(self, server: str) -> str:
        """The person this server belongs to, or an empty text."""
        return owner_of(self._config_of(server))


def _local_reader() -> list[str]:
    """The one local user, whom the engine knows by this id when nobody signs in."""
    return [anonymous.PRINCIPAL] if anonymous.enabled() else []


def _access(readers: Sequence[str]) -> dict[str, Any]:
    roles = [_PERSON if entry == EVERYBODY else entry for entry in readers]
    roles += _local_reader()
    return {
        "classification": "internal",
        "access_public": False,
        "access_read_roles": roles,
        "access_markings": [],
    }


def _quarantined() -> dict[str, Any]:
    """A record whose readers are not known.

    The marking is arbora's; the engine closes a record for everybody who does not hold
    each of its markings, and nobody is given this one.
    """
    return {
        "classification": "restricted",
        "access_public": False,
        "access_read_roles": [],
        "access_markings": ["connector-unconfigured-acl"],
    }


def _listed(properties: Mapping[str, Any]) -> bool:
    """Whether the source sent a list; the engine judges what it says."""
    return isinstance(properties.get(_MEMBER), Mapping)


def _closed(properties: Mapping[str, Any]) -> bool:
    """A list that cannot be read, or a record that its source calls closed."""
    stated = str(properties.get("classification") or "").strip().lower()
    return _MEMBER in properties or stated in _CLOSED


def for_administrators(changes: Any) -> Any:
    """``changes`` as records that the administrators read."""
    return with_readers(changes, (ADMINISTRATORS,))


def with_readers(changes: Any, readers: Sequence[str]) -> Any:
    """``changes`` with ``readers`` on every record that brings no access list."""
    access = _access(checked_readers(readers))

    def governed(record: Any) -> Any:
        properties = record.properties
        if _listed(properties):
            return record
        member = _quarantined() if _closed(properties) else access
        return replace(record, properties={**properties, _MEMBER: dict(member)})

    return replace(
        changes,
        entities=tuple(governed(entity) for entity in changes.entities),
        documents=tuple(governed(document) for document in changes.documents),
        media=tuple(governed(asset) for asset in changes.media),
    )
