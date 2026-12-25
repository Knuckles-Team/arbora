"""Whom a directory named to arbora over SCIM (ARBORA-IDENTITY-R011.3).

One record for each person says which provider named them and with which fields. A provider
reads and changes only its own people, and reads back only what it sent.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from typing import Any
from uuid import uuid4

from .engine import IdentityUnavailable
from .engine_admin import IdentityRefused
from .process_records import ProcessRecords
from .scim import ScimPage, ScimPerson

__all__ = ["NAMESPACE", "ScimPeople"]

NAMESPACE = "arbora.identity.scim-person"
_TRIES = 5


def _digest(*parts: str) -> str:
    """A digest, because a name can hold any character."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _person(principal: str) -> str:
    return f"person:{_digest(principal)}"


def _under(field: str, provider: str) -> str:
    """What the keys of one field of a provider begin with."""
    return f"{field}:{_digest(provider)}:"


def _key(field: str, provider: str, value: str) -> str:
    known = value.casefold() if field == "userName" else value
    return _under(field, provider) + _digest(known)


def _names(person: ScimPerson) -> tuple[str, str]:
    """The keys that lead from what a directory asks for to the person."""
    return (
        _key("userName", person.provider, person.user_name),
        _key("externalId", person.provider, person.external_id),
    )


def _reserved(provider: str, subject: str) -> str:
    return _under("reserved", provider) + _digest(subject)


def _kept(person: ScimPerson) -> dict[str, Any]:
    """What the record holds; the state of the account is the engine's to say."""
    return {name: value for name, value in asdict(person).items() if name != "active"}


class ScimPeople:
    """The people that directories named, kept by arbora's process."""

    def __init__(self, records: ProcessRecords) -> None:
        self._records = records

    async def _read(self, principal: str) -> tuple[ScimPerson | None, int]:
        value, version = await self._records.get(_person(principal))
        if value is None:
            return None, version
        try:
            return ScimPerson(**json.loads(bytes(value))), version
        except (TypeError, ValueError) as damaged:
            raise IdentityUnavailable("a person's record is damaged") from damaged

    async def of(self, provider: str, principal: str) -> ScimPerson | None:
        """The person of this provider, also one that it removed."""
        held, _version = await self._read(principal)
        return held if held is not None and held.provider == provider else None

    async def find(self, provider: str, field: str, value: str) -> ScimPerson | None:
        """The person of this provider with this name; ``None`` for any other."""
        key = _key(field, provider, value)
        principal, _version = await self._records.get(key)
        if not principal:
            return None
        held = await self.of(provider, bytes(principal).decode())
        # A name that the person had before still leads here, but no longer counts.
        return held if held is not None and key in _names(held) else None

    async def page(self, provider: str, start: int, count: int) -> ScimPage:
        """The people of this provider from the place ``start`` on, counted from 1."""
        found = await self._records.scan(_under("externalId", provider))
        named = [bytes(principal).decode() for _key, principal in found if principal]
        asked = named[start - 1 : start - 1 + count]
        read = [await self.of(provider, principal) for principal in asked]
        people = tuple(person for person in read if person is not None)
        return ScimPage(people, len(named), start)

    async def is_named(self, principal: str) -> bool:
        """Whether any provider named this account, now or before."""
        return (await self._read(principal))[0] is not None

    async def reserved(self, provider: str, subject: str) -> str:
        """The id for the account of ``subject``; the same at each call.

        It is written before the account is made, so a creation that stopped halfway is
        known by it. It counts only until the person has a record.
        """
        key = _reserved(provider, subject)
        for _ in range(_TRIES):
            held, version = await self._records.get(key)
            if held is not None:
                return bytes(held).decode()
            await self._records.put(key, version, f"usr:{uuid4()}".encode())
        raise IdentityUnavailable("the id of a new account could not be written")

    async def keep(self, person: ScimPerson, **new: Any) -> ScimPerson:
        """Change these fields of the person's record, or begin it with ``person``.

        The change is made to what is written now, so a call that ran beside this one
        keeps its part. No name leads to somebody who was removed.

        Raises:
            IdentityRefused: another provider named this account.
            IdentityUnavailable: the record could not be written.
        """
        kept = await self._changed(person, new)
        for name in _names(kept):
            await self._lead(name, "" if kept.removed else kept.principal)
        return kept

    async def _changed(self, person: ScimPerson, new: dict[str, Any]) -> ScimPerson:
        key = _person(person.principal)
        for _ in range(_TRIES):
            held, version = await self._read(person.principal)
            if held is not None and held.provider != person.provider:
                raise IdentityRefused("IDENTITY_COLLISION")
            wanted = replace(held or person, **new)
            written = json.dumps(_kept(wanted)).encode()
            if held == wanted or await self._records.put(key, version, written):
                return wanted
        raise IdentityUnavailable("a person's record is written by others all the time")

    async def _lead(self, name: str, principal: str) -> None:
        wanted = principal.encode()
        for _ in range(_TRIES):
            held, version = await self._records.get(name)
            if held is not None and bytes(held) == wanted:
                return
            if await self._records.put(name, version, wanted):
                return
        raise IdentityUnavailable("a person's name is written by others all the time")
