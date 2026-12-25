"""An engine double that keeps accounts, links and arbora's own records for SCIM tests."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from arbora.identity.disabling import DisablingAdmin
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.scim import ScimServiceCredential
from arbora.identity.scim_engine import EngineScimIdentity
from arbora.identity.scim_people import ScimPeople
from arbora.identity.scim_routes import ScimPorts

#: The states that the engine lets an administrator set from each state.
_EDGES = {
    "active": {"disabled", "pending_reset", "deprovisioned"},
    "disabled": {"active", "pending_reset", "deprovisioned"},
    "pending_reset": {"disabled", "deprovisioned"},
    "pending_verification": {"disabled", "deprovisioned"},
    "deprovisioned": set(),
}


def _require_edge(now: str, status: str) -> None:
    if status != now and status not in _EDGES[now]:
        raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")


class Records:
    """The process's records with the versions of the engine."""

    def __init__(self) -> None:
        self.held: dict[str, tuple[bytes, int]] = {}

    async def get(self, key: str) -> tuple[bytes | None, int]:
        return self.held.get(key, (None, 0))

    async def asker(self) -> tuple[None, dict[str, str]]:
        return None, {"principal": "arbora"}

    async def scan(self, prefix: str) -> list[tuple[str, bytes]]:
        rows = sorted(self.held.items())
        return [(key, held) for key, (held, _) in rows if key.startswith(prefix)]

    async def put(self, key: str, version: int, new: bytes) -> bool:
        if (await self.get(key))[1] != version:
            return False
        self.held[key] = (new, version + 1)
        return True


class Engine:
    """Accounts with a status, and the subjects that each provider links to them.

    ``linked`` holds whom the provider ``one`` links; the account of such a person exists.
    """

    def __init__(self, **linked: str) -> None:
        self.linked = {("one", subject): who for subject, who in linked.items()}
        self.providers = {"one": "oidc", "two": "oidc"}
        self.accounts = {who: _person(who) for who in linked.values()}
        self.status: dict[str, str] = {}
        self.calls: list[str] = []
        #: The marks of both sides, shared by every port over this engine.
        self.marks = Records()

    async def identity(
        self,
        _client: Any,
        _claims: Any,
        family: str,
        op: str,
        request: Mapping[str, Any] | None = None,
        *,
        expect: str,
    ) -> Any:
        self.calls.append(f"{family}.{op}")
        assert request != {}, "the engine refuses an empty request"
        await asyncio.sleep(0)  # Another call may run in between, as with the engine.
        return getattr(self, op)(**(request or {}))

    def list(self) -> Any:
        return [{"idp_id": one, "kind": kind} for one, kind in self.providers.items()]

    def get(self, id: str) -> Mapping[str, Any]:
        if id not in self.accounts:
            raise IdentityRefused("IDENTITY_NOT_FOUND")
        return self.accounts[id] | self._status_of(id)

    def _status_of(self, id: str) -> dict[str, str]:
        return {"status": self.status.get(id, "active")}

    def resolve_link(self, idp_id: str, subject: str) -> dict[str, str]:
        if (idp_id, subject) not in self.linked:
            raise IdentityRefused("IDENTITY_NOT_FOUND")
        return {"principal_id": self.linked[idp_id, subject]}

    def link(self, idp_id: str, subject: str, principal_id: str) -> None:
        self._require_no_link(idp_id, subject)
        self.linked[idp_id, subject] = principal_id

    def _require_no_link(self, idp_id: str, subject: str) -> None:
        if (idp_id, subject) in self.linked:
            raise IdentityRefused("IDENTITY_COLLISION")

    def create(self, principal_id: str, username: str, **_more: Any) -> dict[str, str]:
        names = {one["username"] for one in self.accounts.values()}
        if principal_id in self.accounts or username in names:
            raise IdentityRefused("IDENTITY_COLLISION")
        self.accounts[principal_id] = _person(username)
        self.status[principal_id] = "active"
        return {"principal_id": principal_id}

    def set_status(self, principal_id: str, status: str) -> dict[str, Any]:
        _require_edge(self.get(principal_id)["status"], status)
        self.status[principal_id] = status
        return {}

    def revoke_all(self, **_who: str) -> None:
        return None


def _person(name: str) -> dict[str, Any]:
    return {"username": name, "kind": "human", "is_bootstrap": False}


def marked(engine: Any) -> DisablingAdmin:
    """Arbora's own port over ``engine``, with the marks that every port of it shares."""
    return DisablingAdmin(engine, engine.marks)


def disable_by_arbora(engine: Any, principal: str) -> None:
    """What an administrator of arbora does."""
    request = {"principal_id": principal, "status": "disabled"}
    claims = {"principal": "usr:admin"}
    asyncio.run(
        marked(engine).identity(
            None, claims, "user", "set_status", request, expect="done"
        )
    )


def scim(engine: Any, *providers: str) -> tuple[ScimPorts, list[Mapping[str, str]]]:
    """The ports of these providers over one engine; the token is the provider's name."""
    people, events = ScimPeople(Records()), list[Mapping[str, str]]()  # type: ignore[arg-type]
    credentials = {f"tok-{one}": ScimServiceCredential(one, one) for one in providers}

    port = marked(engine).for_directory()

    def of(provider: str) -> EngineScimIdentity:
        return EngineScimIdentity(port, people, provider)

    return ScimPorts(credentials, of, events.append), events
