"""The accounts behind SCIM, one provider at a time (ARBORA-IDENTITY-R011.3).

A provider reaches an account only when three things hold: it named the person itself, the
engine links the account to this provider now, and the account is a person's. Every call
asks for them before it changes anything. All other accounts, the emergency account and
the services among them, get the answer for nobody.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .engine_admin import IdentityRefused
from .scim import ScimPage, ScimPerson, ScimUser, ScimUserInvalid

__all__ = ["EngineScimIdentity"]

_NOBODY = "IDENTITY_NOT_FOUND"
#: The kinds of provider that people sign in with; only these can link an account.
_SIGN_IN = frozenset({"oidc", "saml", "ldap"})


def _subject(user: ScimUser) -> str:
    """Whom the sign-in means; without it a removal could not end the right sessions."""
    if not user.external_id:
        needed = "externalId is missing; map it to the subject of the sign-in"
        raise ScimUserInvalid(needed)
    return user.external_id


def _require_same_subject(held: ScimPerson, user: ScimUser) -> None:
    if user.external_id not in {None, held.external_id}:
        raise ScimUserInvalid("externalId can not be changed", "mutability")


def _is_a_persons(account: Any) -> bool:
    read = account if isinstance(account, Mapping) else {}
    return read.get("kind") == "human" and read.get("is_bootstrap") is False


class EngineScimIdentity:
    """The people of one provider.

    ``provider`` is the id under which the engine knows it. The link that a directory makes
    is then the one of the sign-in at the same provider, and of no other. What takes a right
    away is done first, before anything that can be refused.
    """

    def __init__(self, port: Any, people: Any, provider: str) -> None:
        self._port, self._people, self._provider = port, people, provider

    async def create_user(self, user: ScimUser) -> ScimPerson:
        """Create the person, or finish a creation that stopped halfway.

        The state is set before the link, so nobody signs in to an account that the
        directory wants disabled.
        """
        subject = _subject(user)
        await self._require_free_name(user, subject)
        linked = await self._linked(subject)
        principal = linked or await self._account(subject, user)
        await self._people.require_free(self._provider, principal)
        await self._set_active(principal, user.active)
        if not linked:
            link = self._link(subject)
            await self._call("idp", "link", **link, principal_id=principal)
        names = (user.user_name, subject)
        person = ScimPerson(self._provider, principal, *names, user.active)
        await self._people.keep(person)
        return person

    async def list_users(self, start: int, count: int) -> ScimPage:
        """The people of this provider from the place ``start`` on, counted from 1."""
        return await self._people.page(self._provider, start, count)

    async def find_user(self, field: str, value: str) -> ScimPerson | None:
        """The person of this provider with this name, unless it removed them."""
        named = await self._people.find(self._provider, field, value)
        return named if named is not None and await self._is_ours(named) else None

    async def get_user(self, user_id: str) -> ScimPerson:
        """The person, if this provider may change the account now."""
        held = await self._people.of(self._provider, user_id)
        if held is None or held.removed or not await self._is_ours(held):
            raise IdentityRefused(_NOBODY)
        return held

    async def update_user(self, user_id: str, user: ScimUser) -> ScimPerson:
        held = await self.get_user(user_id)
        if not user.active:
            held = await self._switched(held, False)
        _require_same_subject(held, user)
        await self._require_free_name(user, held.external_id)
        return await self._switched(
            replace(held, user_name=user.user_name), user.active
        )

    async def set_active(self, user_id: str, active: bool) -> ScimPerson:
        return await self._switched(await self.get_user(user_id), active)

    async def deactivate_user(self, user_id: str) -> None:
        """Take the person out; owned data is kept (ARBORA-IDENTITY-R011)."""
        held = await self.set_active(user_id, False)
        await self._people.keep(replace(held, removed=True))

    async def _switched(self, person: ScimPerson, active: bool) -> ScimPerson:
        await self._set_active(person.principal, active)
        new = replace(person, active=active)
        await self._people.keep(new)
        return new

    async def _set_active(self, principal: str, active: bool) -> None:
        """Let the person in, or keep them out and end every session."""
        status = "active" if active else "disabled"
        await self._call("user", "set_status", principal_id=principal, status=status)
        if not active:
            await self._call("session", "revoke_all", id=principal)

    async def _require_free_name(self, user: ScimUser, subject: str) -> None:
        """Refuse a ``userName`` that this provider gave to somebody else."""
        named = await self._people.find(self._provider, "userName", user.user_name)
        if named is not None and named.external_id != subject:
            raise IdentityRefused("IDENTITY_COLLISION")

    async def _is_ours(self, held: ScimPerson) -> bool:
        """Whether the engine still links the account to this provider, as a person's."""
        try:
            return await self._linked(held.external_id) == held.principal
        except IdentityRefused as refused:
            if refused.code != _NOBODY:
                raise
            return False

    async def _linked(self, subject: str) -> str:
        """The account that this provider links ``subject`` to, or an empty text.

        Raises:
            IdentityRefused: the account is no person's.
        """
        found = await self._if_there(
            "idp", "resolve_link", expect="linked_principal", **self._link(subject)
        )
        principal = str((found or {}).get("principal_id") or "")
        if principal and not _is_a_persons(await self._read(principal)):
            raise IdentityRefused(_NOBODY)
        return principal

    async def _account(self, subject: str, user: ScimUser) -> str:
        """The new account of ``subject``, also when an earlier call made it already.

        Its id is written down before the account is made. A repeat therefore finishes this
        account, and it never takes over another one of the same name.
        """
        await self._require_registered()
        principal = await self._people.reserved(self._provider, subject)
        try:
            await self._call(
                "user",
                "create",
                expect="principal",
                principal_id=principal,
                username=user.user_name,
                roles=[],
                kind="human",
            )
        except IdentityRefused as refused:
            made = refused.code == "IDENTITY_COLLISION" and await self._read(principal)
            if not made:
                raise
        return str(principal)

    async def _require_registered(self) -> None:
        """Refuse before an account is made that could not be linked to anything."""
        rows = await self._call("idp", "list", expect="idps") or ()
        kinds = {row.get("idp_id"): row.get("kind") for row in rows}
        if kinds.get(self._provider) not in _SIGN_IN:
            raise IdentityRefused("SCIM_PROVIDER_UNKNOWN")

    async def _read(self, principal: str) -> Any:
        return await self._if_there("user", "get", expect="user", id=principal)

    async def _if_there(self, family: str, op: str, **request: Any) -> Any:
        """What the call reads, or ``None`` when the engine knows nothing of the kind."""
        try:
            return await self._call(family, op, **request)
        except IdentityRefused as refused:
            if refused.code != _NOBODY:
                raise
            return None

    def _link(self, subject: str) -> dict[str, str]:
        return {"idp_id": self._provider, "subject": subject}

    async def _call(
        self, family: str, op: str, *, expect: str = "done", **request: Any
    ) -> Any:
        # The engine refuses an empty request where a call takes none.
        sent = request or None
        return await self._port.identity(None, {}, family, op, sent, expect=expect)
