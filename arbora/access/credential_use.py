"""Scoped credential reuse (ARBORA-IDENTITY-R023.1 to R023.5).

One person's connected account is used by another agent only under an explicit engine
grant for that agent, connector and purpose. The account itself, its renewal and its end
belong to the account store (ARBORA-IDENTITY-R059.7); nothing here keeps or renews a token.
An account that is not connected refuses at once: a call never waits for a sign-in.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import SimpleNamespace
from typing import Any, Protocol

from arbora.security.audit_event import audit_event

logger = logging.getLogger(__name__)

__all__ = [
    "CredentialRefusal",
    "CredentialRefused",
    "CredentialUse",
    "CredentialUseGrant",
    "CredentialUseRequest",
    "resolve_credential",
]

TOKEN_PROFILES = frozenset({"jwt_oidc", "opaque"})
_SUPPLIED_ACTOR_FIELDS = frozenset(
    {"actor", "principal", "owner", "connector", "agent"}
)


class CredentialRefusal(StrEnum):
    REQUEST_INVALID = "CREDENTIAL_REQUEST_INVALID"
    REUSE_DENIED = "REUSE_DENIED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    EXPIRED = "CREDENTIAL_EXPIRED"
    INTERACTION_REQUIRED = "INTERACTION_REQUIRED"


class CredentialRefused(Exception):
    """A refusal; its text is the code alone (never a code, verifier or token)."""

    def __init__(self, refusal: CredentialRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise CredentialRefused(CredentialRefusal.REQUEST_INVALID)
    return value


@dataclass(frozen=True, slots=True)
class CredentialUseRequest:
    tenant: str
    owner_principal: str
    requesting_principal: str
    client: str
    connector: str
    provider: str
    audience: str
    scopes: tuple[str, ...]
    resource: str
    operation: str

    def __post_init__(self) -> None:
        for name in (
            "tenant",
            "owner_principal",
            "requesting_principal",
            "client",
            "connector",
            "provider",
            "audience",
            "resource",
            "operation",
        ):
            _text(getattr(self, name))
        scopes = tuple(sorted({_text(scope) for scope in self.scopes}))
        if not scopes:
            raise CredentialRefused(CredentialRefusal.REQUEST_INVALID)
        object.__setattr__(self, "scopes", scopes)

    @classmethod
    def from_verified(
        cls,
        caller: Any,
        params: Mapping[str, Any],
        *,
        connector: str,
        owner: str | None = None,
    ) -> CredentialUseRequest:
        """Build a request from the verified caller and the admitted connector only.

        A request field that names an actor, owner or connector grants nothing: it refuses.
        """
        if _SUPPLIED_ACTOR_FIELDS & set(params):
            raise CredentialRefused(CredentialRefusal.REQUEST_INVALID)
        return cls(
            tenant=str(caller.tenant),
            owner_principal=owner or str(caller.principal),
            requesting_principal=str(caller.principal),
            client=str(getattr(caller, "client", None) or caller.principal),
            connector=connector,
            provider=str(params.get("provider", "")),
            audience=str(params.get("audience", "")),
            scopes=tuple(params.get("scopes", ())),
            resource=str(params.get("resource", "")),
            operation=str(params.get("operation", "")),
        )


@dataclass(frozen=True, slots=True)
class CredentialUseGrant:
    request: CredentialUseRequest
    engine_decision_ref: str
    expires_at: int
    revocation_revision: int
    token_profile: str

    def __post_init__(self) -> None:
        if self.token_profile not in TOKEN_PROFILES:
            raise CredentialRefused(CredentialRefusal.REQUEST_INVALID)
        _text(self.engine_decision_ref)


class CredentialUse(Protocol):
    """The ports of one resolution; each answers from the engine or the account store."""

    @property
    def decide(self) -> Callable[[CredentialUseRequest], Awaitable[Mapping[str, Any]]]:
        """The engine's answer about this use."""

    @property
    def account(self) -> Callable[[CredentialUseRequest], Awaitable[Mapping[str, Any]]]:
        """The owner's account, usable now; it raises :class:`CredentialRefused` else."""

    @property
    def emit(self) -> Callable[[Mapping[str, str]], None]: ...

    @property
    def clock(self) -> Callable[[], float]: ...


async def resolve_credential(
    request: CredentialUseRequest,
    ports: CredentialUse,
    *,
    op: Any = None,
) -> Mapping[str, Any]:
    """Return the usable credential record, or raise :class:`CredentialRefused`."""
    evidence: dict[str, str] = {}
    try:
        await _authorize(request, ports, evidence)
        record = await ports.account(request)
        evidence["outcome"] = "ok"
        return record
    except CredentialRefused as refused:
        evidence["refusal_code"] = refused.refusal.value
        evidence["outcome"] = "refused"
        raise
    finally:
        _audit(request, ports, evidence, op)


async def _authorize(
    request: CredentialUseRequest, ports: CredentialUse, evidence: dict[str, str]
) -> CredentialUseGrant:
    try:
        answer = await ports.decide(request)
    except Exception:  # an unanswered question grants nothing
        logger.warning("credential authority call failed", exc_info=True)
        raise CredentialRefused(CredentialRefusal.PROVIDER_UNAVAILABLE) from None
    if not answer.get("allow"):
        raise CredentialRefused(CredentialRefusal.REUSE_DENIED)
    if int(answer.get("expires_at", 0)) * 1000 <= int(ports.clock() * 1000):
        raise CredentialRefused(CredentialRefusal.EXPIRED)
    evidence["engine_decision_ref"] = str(answer.get("decision_ref", ""))
    cross = request.owner_principal != request.requesting_principal
    evidence["use"] = "cross_agent" if cross else "own"
    return CredentialUseGrant(
        request=request,
        engine_decision_ref=str(answer.get("decision_ref", "")),
        expires_at=int(answer.get("expires_at", 0)),
        revocation_revision=int(answer.get("revocation_revision", 0)),
        token_profile=str(answer.get("token_profile", "")),
    )


def _audit(
    request: CredentialUseRequest,
    ports: CredentialUse,
    evidence: dict[str, str],
    op: Any,
) -> None:
    caller = SimpleNamespace(
        principal=request.requesting_principal, tenant=request.tenant, request_id=""
    )
    fields = {
        "client": request.client,
        "provider": request.provider,
        "scopes": " ".join(request.scopes),
        "resource": request.resource,
        "credential_operation": request.operation,
        "owner": request.owner_principal,
        **evidence,
    }
    event = audit_event(
        op
        or SimpleNamespace(
            id="credential.use", executor=SimpleNamespace(value="caller")
        ),
        {},
        caller,
        SimpleNamespace(value="fleet"),
        evidence.get("outcome", "refused"),
        evidence={key: value for key, value in fields.items() if value},
    )
    ports.emit(event)
