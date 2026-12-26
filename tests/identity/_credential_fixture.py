"""Doubles for scoped credential reuse: the engine's grants and the owner's account."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from arbora.access.credential_use import CredentialRefused, CredentialUseRequest

NOW = 1_800_000_000.0
TOKEN = "tok-" + "z" * 30
CALLER = SimpleNamespace(tenant="t1", principal="bob", client="cli-b", request_id="r1")
_BASE_REQUEST = CredentialUseRequest(
    tenant="t1",
    owner_principal="ada",
    requesting_principal="bob",
    client="cli-b",
    connector="mail-mcp",
    provider="idp",
    audience="https://api.example.test",
    scopes=("mail.read",),
    resource="mailbox:ada",
    operation="read",
)


def request(**changes: Any) -> CredentialUseRequest:
    return replace(_BASE_REQUEST, **changes)


class Ports:
    """The engine says ``granted``; the account answers or refuses."""

    def __init__(self, *, profile: str = "jwt_oidc", granted: bool = True) -> None:
        self.profile = profile
        self.granted = granted
        self.expires_at = int(NOW) + 3600
        self.refusal: CredentialRefused | None = None
        self.events: list[dict[str, str]] = []
        self.decisions = 0
        self.reads = 0

    def clock(self) -> float:
        return NOW

    def emit(self, event: Mapping[str, str]) -> None:
        self.events.append(dict(event))

    async def decide(self, request: CredentialUseRequest) -> dict[str, Any]:
        self.decisions += 1
        return {
            "allow": self.granted,
            "decision_ref": "dec-1",
            "expires_at": self.expires_at,
            "revocation_revision": 2,
            "token_profile": self.profile,
        }

    async def account(self, request: CredentialUseRequest) -> Mapping[str, Any]:
        self.reads += 1
        if self.refusal is not None:
            raise self.refusal
        return {"headers": {"Authorization": f"Bearer {TOKEN}"}, "revision": "r1"}
