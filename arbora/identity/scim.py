"""Typed model for the SCIM 2.0 service credential (ARBORA-IDENTITY-R011).

Slices .1 (credential) and .2.1 (User resource model); handlers and routes follow.
The create/update/patch/deactivate server surface is a later slice.
"""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .engine import IdentityUnavailable


class ScimUserInvalid(IdentityUnavailable):
    """The sent user is no valid SCIM user; the same call would fail again."""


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


SCIM_USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"


@dataclass(frozen=True, slots=True)
class ScimUser:
    """A validated SCIM 2.0 User resource (ARBORA-IDENTITY-R011.2.1)."""

    user_name: str
    active: bool = True
    external_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.user_name, str) or not self.user_name.strip():
            raise ScimUserInvalid("SCIM user requires a userName")
        if not isinstance(self.active, bool):
            raise ScimUserInvalid("SCIM user active must be a boolean")
        if self.external_id is not None and (
            not isinstance(self.external_id, str) or not self.external_id
        ):
            raise ScimUserInvalid("SCIM user externalId must be non-empty")

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> ScimUser:
        """Parse a SCIM User payload, refusing a malformed one."""
        schemas = payload.get("schemas")
        if not isinstance(schemas, list) or SCIM_USER_SCHEMA not in schemas:
            raise ScimUserInvalid("SCIM payload lacks the User schema")
        user_name = payload.get("userName")
        external_id = payload.get("externalId")
        active = payload.get("active", True)
        if not isinstance(active, bool):
            raise ScimUserInvalid("SCIM user active must be a boolean")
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
    """Injected identity port the SCIM handlers drive (ARBORA-IDENTITY-R011.2.3)."""

    # A port may answer synchronously or with an engine-backed awaitable; the
    # routes settle either form.
    def create_user(self, user: ScimUser) -> str | Awaitable[str]: ...

    def update_user(self, user_id: str, user: ScimUser) -> None | Awaitable[None]: ...

    def deactivate_user(self, user_id: str) -> None | Awaitable[None]: ...


def _require_port(port: ScimIdentityPort | None) -> ScimIdentityPort:
    if port is None:
        raise IdentityUnavailable("SCIM identity port is not configured")
    return port


def scim_create_user(
    port: ScimIdentityPort | None, payload: Mapping[str, object]
) -> str | Awaitable[str]:
    """Validate a SCIM User payload and create it; returns the new user id."""
    user = ScimUser.from_payload(payload)
    return _require_port(port).create_user(user)


def scim_update_user(
    port: ScimIdentityPort | None, user_id: str, payload: Mapping[str, object]
) -> Any:
    """Validate a full SCIM User resource (``PUT``) and apply it to an existing user."""
    user = ScimUser.from_payload(payload)
    return _require_port(port).update_user(user_id, user)


def scim_patch_user(
    port: ScimIdentityPort | None, user_id: str, payload: Mapping[str, object]
) -> Any:
    """Validate a SCIM User payload and apply it to an existing user."""
    user = ScimUser.from_payload(payload)
    return _require_port(port).update_user(user_id, user)


def scim_deactivate_user(port: ScimIdentityPort | None, user_id: str) -> Any:
    """Deactivate a user; the port must never delete the user's owned data."""
    return _require_port(port).deactivate_user(user_id)
