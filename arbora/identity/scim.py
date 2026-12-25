"""Typed model for the SCIM 2.0 service credential (ARBORA-IDENTITY-R011).

Slices .1 (credential) and .2.1 (User resource model); handlers and routes follow.
The create/update/patch/deactivate server surface is a later slice.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol

from .engine import IdentityUnavailable

SCIM_USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
SCIM_PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
SCIM_LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
_MAX_OPERATIONS = 100
#: The most people of one page; a directory asks for the next page by its start.
MAX_PAGE = 100


class ScimUserInvalid(IdentityUnavailable):
    """The sent call is not one that can work; ``kind`` is the standard's word for it."""

    def __init__(self, detail: str, kind: str = "invalidValue") -> None:
        super().__init__(detail)
        self.detail, self.kind = detail, kind


@dataclass(frozen=True, slots=True)
class ScimPerson:
    """Somebody whom one provider named, with the fields that it sent.

    ``active`` is the state of the account at the time of an answer; no record holds it.
    """

    provider: str
    principal: str
    user_name: str
    external_id: str
    active: bool = True
    removed: bool = False

    def resource(self) -> dict[str, Any]:
        """The person as the standard writes a user."""
        return {
            "schemas": [SCIM_USER_SCHEMA],
            "id": self.principal,
            "userName": self.user_name,
            "externalId": self.external_id,
            "active": self.active,
            "meta": {"resourceType": "User"},
        }


@dataclass(frozen=True, slots=True)
class ScimPage:
    """Some people of one provider, and how many it has in all."""

    people: tuple[ScimPerson, ...]
    total: int
    start: int = 1

    def resource(self) -> dict[str, Any]:
        """The answer to a query, as the standard writes it."""
        return {
            "schemas": [SCIM_LIST_SCHEMA],
            "totalResults": self.total,
            "startIndex": self.start,
            "itemsPerPage": len(self.people),
            "Resources": [person.resource() for person in self.people],
        }


def _attribute(path: object) -> str:
    """The name of an attribute in lower case, without the schema before it."""
    text = str(path or "").casefold()
    return text.removeprefix(f"{SCIM_USER_SCHEMA.casefold()}:")


def _changes(operation: object) -> list[tuple[str, object]]:
    """What one operation of a PATCH sets; an attribute it can not set has no value."""
    if not isinstance(operation, Mapping):
        raise ScimUserInvalid("an operation must be an object", "invalidSyntax")
    said = {str(key).casefold(): value for key, value in operation.items()}
    path, value = _attribute(said.get("path")), said.get("value")
    if str(said.get("op")).casefold() not in {"add", "replace"}:
        return [(path or "remove", None)]
    if path:
        return [(path, value)]
    if not isinstance(value, Mapping):
        raise ScimUserInvalid("an operation without a path needs an object")
    return _named(value)


def _single(value: object) -> object:
    """The one value of a list; anything else as it is."""
    match value:
        case [{"value": one}]:
            return one
    return value


def _truth(value: object) -> bool:
    """``active`` as directories send it: some write a text, some a list of one value."""
    value = _single(value)
    known = {"true": True, "false": False}
    text = str(value).casefold() if isinstance(value, (bool, str)) else ""
    if text not in known:
        raise ScimUserInvalid("active must be true or false")
    return known[text]


def _lower(payload: Mapping[str, object]) -> dict[str, object]:
    """The attributes by their name in lower case; the standard reads each case alike."""
    return dict(_named(payload))


def _named(payload: Mapping[str, object]) -> list[tuple[str, object]]:
    """The attributes in their order; what disables stands last, so that it counts."""
    named = [(_attribute(key), value) for key, value in payload.items()]
    return sorted(named, key=lambda one: one[0] == "active" and _says_no(one[1]))


def _says_no(value: object) -> bool:
    try:
        return not _truth(value)
    except ScimUserInvalid:
        return False


def _operations(payload: Mapping[str, object]) -> list[object]:
    """The operations of a PATCH message; a message of another kind is refused."""
    said = _lower(payload)
    schemas, operations = said.get("schemas"), said.get("operations")
    if not isinstance(schemas, list) or SCIM_PATCH_SCHEMA not in schemas:
        raise ScimUserInvalid("the call lacks the PatchOp schema", "invalidSyntax")
    if not isinstance(operations, list) or not 0 < len(operations) <= _MAX_OPERATIONS:
        raise ScimUserInvalid("Operations must hold 1 to 100 entries", "invalidSyntax")
    return operations


def _set_active(operation: object) -> list[bool]:
    """What one operation says of ``active``; it must say nothing else."""
    changes = _changes(operation)
    if any(name != "active" for name, _value in changes):
        raise ScimUserInvalid("only active can be changed", "invalidPath")
    return [_truth(value) for _name, value in changes]


def _said_beside(operation: object) -> list[bool]:
    """What an operation that is refused still says readably of ``active``."""
    try:
        return [
            _truth(value) for name, value in _changes(operation) if name == "active"
        ]
    except ScimUserInvalid:
        return []


def patched_active(
    payload: Mapping[str, object],
) -> tuple[bool | None, ScimUserInvalid | None]:
    """What a PATCH does to ``active``, and why the rest of it is refused, if it is."""
    values: list[bool] = []
    refusal: ScimUserInvalid | None = None
    for operation in _operations(payload):
        try:
            values += _set_active(operation)
        except ScimUserInvalid as refused:
            refusal = refusal or refused
            values += _said_beside(operation)
    return (values[-1] if values else None), refusal


def _disables(payload: Mapping[str, object]) -> bool:
    """Whether a sent user is to go out, however the rest of it reads."""
    return _says_no(_lower(payload).get("active"))


def page_of(start: str, count: str) -> tuple[int, int]:
    """The first place and the number of people that a query asks for.

    The standard counts from 1, reads a smaller start as 1 and a negative count as 0.
    """
    try:
        return max(int(start), 1), min(max(int(count), 0), MAX_PAGE)
    except ValueError as unreadable:
        raise ScimUserInvalid("startIndex and count must be numbers") from unreadable


_FILTER = re.compile(
    r"\s*(?:urn:ietf:params:scim:schemas:core:2\.0:User:)?(userName|externalId)"
    r'\s+eq\s+("(?:[^"\\]|\\.){1,512}")\s*',
    re.IGNORECASE,
)
_FIELDS = MappingProxyType({"username": "userName", "externalid": "externalId"})


def sought(text: str) -> tuple[str, str]:
    """The field and the value of the one filter that arbora answers."""
    asked = _FILTER.fullmatch(text)
    if asked is None:
        refusal = 'only userName eq "..." or externalId eq "..." is answered'
        raise ScimUserInvalid(refusal, "invalidFilter")
    try:
        return _FIELDS[asked[1].casefold()], str(json.loads(asked[2]))
    except ValueError as unreadable:
        raise ScimUserInvalid("unreadable value", "invalidFilter") from unreadable


@dataclass(frozen=True, slots=True)
class ScimServiceCredential:
    """A SCIM service credential, scoped to exactly one provider."""

    provider_id: str
    token_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.provider_id, str) or not self.provider_id:
            raise IdentityUnavailable("SCIM credential requires a provider id")
        if not isinstance(self.token_id, str) or not self.token_id:
            raise IdentityUnavailable("SCIM credential requires a token id")

    def authorizes(self, requested_provider_id: str) -> bool:
        """A token scoped to a different provider is refused by its caller."""
        return requested_provider_id == self.provider_id


@dataclass(frozen=True, slots=True)
class ScimUser:
    """A validated SCIM 2.0 User resource (ARBORA-IDENTITY-R011.2.1)."""

    user_name: str
    #: ``None`` when the directory did not say it; then nobody's state changes.
    active: bool | None = None
    external_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.user_name, str) or not self.user_name.strip():
            raise ScimUserInvalid("SCIM user requires a userName")
        if not isinstance(self.active, bool | None):
            raise ScimUserInvalid("SCIM user active must be a boolean")
        if self.external_id is not None and (
            not isinstance(self.external_id, str) or not self.external_id
        ):
            raise ScimUserInvalid("SCIM user externalId must be non-empty")

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> ScimUser:
        """Parse a SCIM User payload, refusing a malformed one."""
        said = _lower(payload)
        schemas = said.get("schemas")
        if not isinstance(schemas, list) or SCIM_USER_SCHEMA not in schemas:
            raise ScimUserInvalid("SCIM payload lacks the User schema", "invalidSyntax")
        user_name = said.get("username")
        external_id = said.get("externalid")
        active = _truth(said["active"]) if "active" in said else None
        return cls(
            user_name=user_name if isinstance(user_name, str) else "",
            active=active,
            external_id=external_id if isinstance(external_id, str) else None,
        )


class ScimCredentialRefused(IdentityUnavailable):
    """A SCIM request carried a missing, unknown or wrong-provider credential."""


def check_scim_credential(
    credentials: Mapping[str, ScimServiceCredential],
    bearer_token: str | None,
    requested_provider_id: str,
) -> ScimServiceCredential:
    """Gate a SCIM request on its bearer token (ARBORA-IDENTITY-R011.2.2).

    ``credentials`` maps bearer tokens to their provider-scoped credential.
    Fails closed with ``ScimCredentialRefused`` for a missing or unknown token
    or one scoped to a different provider.
    """
    if not isinstance(bearer_token, str) or not bearer_token:
        raise ScimCredentialRefused("SCIM request lacks a bearer credential")
    credential = credentials.get(bearer_token)
    if credential is None:
        raise ScimCredentialRefused("SCIM bearer credential is unknown")
    if not credential.authorizes(requested_provider_id):
        raise ScimCredentialRefused("SCIM credential is scoped to a different provider")
    return credential


class ScimIdentityPort(Protocol):
    """The people of one provider, as the handlers use them (ARBORA-IDENTITY-R011.2.3)."""

    async def create_user(self, user: ScimUser) -> ScimPerson: ...

    async def find_user(self, field: str, value: str) -> ScimPerson | None: ...

    async def list_users(self, start: int, count: int) -> ScimPage: ...

    async def get_user(self, user_id: str) -> ScimPerson: ...

    async def update_user(self, user_id: str, user: ScimUser) -> ScimPerson: ...

    async def set_active(self, user_id: str, active: bool) -> ScimPerson: ...

    async def deactivate_user(self, user_id: str) -> None: ...


async def scim_create_user(
    port: ScimIdentityPort, payload: Mapping[str, object]
) -> ScimPerson:
    """Validate a SCIM User payload and create the person."""
    return await port.create_user(ScimUser.from_payload(payload))


async def _take_out(
    port: ScimIdentityPort, user_id: str, payload: Mapping[str, object]
) -> None:
    if _disables(payload):
        await port.set_active(user_id, False)


async def scim_update_user(
    port: ScimIdentityPort, user_id: str, payload: Mapping[str, object]
) -> ScimPerson:
    """Apply a whole SCIM User (``PUT``) to an existing person.

    Whoever is to go out goes out first, also when the rest is refused afterwards.
    """
    await _take_out(port, user_id, payload)
    return await port.update_user(user_id, ScimUser.from_payload(payload))


async def scim_patch_user(
    port: ScimIdentityPort, user_id: str, payload: Mapping[str, object]
) -> ScimPerson:
    """Apply a PATCH; only ``active`` can be changed this way.

    A PATCH that takes somebody out does so also when it asks for something else. It is
    refused afterwards, so that the directory learns that the rest was not done.
    """
    return await _apply(port, user_id, *patched_active(payload))


async def _apply(
    port: ScimIdentityPort,
    user_id: str,
    active: bool | None,
    refusal: ScimUserInvalid | None,
) -> ScimPerson:
    """Do what is allowed, then say what is refused."""
    if active is None or (active and refusal):
        raise refusal or ScimUserInvalid("only active can be changed", "invalidPath")
    person = await port.set_active(user_id, active)
    if refusal:
        done = f"the person is disabled; {refusal.detail}"
        raise ScimUserInvalid(done, refusal.kind)
    return person


async def scim_deactivate_user(port: ScimIdentityPort, user_id: str) -> None:
    """Take a person out; the port must never delete what they own."""
    await port.deactivate_user(user_id)
