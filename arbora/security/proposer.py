"""Who asks for an approval, from the verified session only (ARBORA-OPS-R918.15).

A request belongs to the principal of the session it was made in. It counts as a service's
request only when the verified token itself shows a service that acts for nobody else.
Whatever shows neither a person nor such a service is ``unknown``, and a decision about its
request then needs an entry of the directory to compare with. No parameter, name in a
request or stored item is read here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = [
    "HUMAN",
    "SERVICE",
    "UNKNOWN",
    "acts_for_another",
    "client_of",
    "is_direct_service",
    "is_service",
    "named_client",
    "proposer_of",
]

HUMAN = "human"
SERVICE = "service"
UNKNOWN = "unknown"

#: Claims that only the token of a signed-in person carries.
_PERSON_CLAIMS = ("email", "given_name", "family_name", "sid", "nonce", "auth_time")
#: What Arbora's own issuer calls a principal that is no person.
_DECLARED_SERVICES = frozenset({"service", "agent"})


def acts_for_another(claims: Mapping[str, Any]) -> bool:
    """Whether a verified token was issued to one party to act for another."""
    # An empty ``act`` names another party too; only an absent or empty chain names none.
    return claims.get("act") is not None or claims.get("delegation") not in (
        None,
        [],
        (),
    )


def client_of(claims: Mapping[str, Any]) -> str:
    """The client a verified token was issued to, or empty when it is not plain.

    Only ``azp`` names it. A token that names two clients or acts for another party has
    none.
    """
    client = claims.get("azp")
    if not isinstance(client, str) or acts_for_another(claims):
        return ""
    return client if claims.get("client_id", client) == client else ""


def named_client(claims: Mapping[str, Any]) -> str:
    """Any client that a verified token names, for records only."""
    named = (claims.get("azp"), claims.get("client_id"))
    return next((name for name in named if isinstance(name, str) and name), "")


def is_service(claims: Mapping[str, Any]) -> bool:
    """Whether a verified token shows a service that acts in its own name."""
    if acts_for_another(claims) or any(claims.get(name) for name in _PERSON_CLAIMS):
        return False
    declared = claims.get("principal_kind")
    if declared is not None:
        return str(declared) in _DECLARED_SERVICES
    return _client_is_the_subject(claims)


def _client_is_the_subject(claims: Mapping[str, Any]) -> bool:
    """Whether a client got this token for itself, in one of the providers' forms."""
    client = claims.get("azp") or claims.get("client_id") or claims.get("cid")
    if not isinstance(client, str) or not client:
        return False
    if (
        claims.get("sub") in (client, f"{client}@clients")
        or claims.get("idtyp") == "app"
    ):
        return True
    named = claims.get("client_id") or claims.get("clientId")
    account = f"service-account-{client}".lower()
    return named == client and claims.get("preferred_username") == account


def proposer_of(session: Any) -> tuple[str, str]:
    """``(principal, kind)`` of the party that asks in ``session``.

    A token issued to act for a person names that person as its subject, so the person is
    the proposer and the request is never a service's.
    """
    actor = getattr(session, "actor", None)
    if actor is None:
        return "", UNKNOWN
    principal = str(actor.actor_id or "")
    if actor.authenticated is not True:
        return principal, UNKNOWN
    if str(actor.actor_type) == HUMAN:
        return principal, HUMAN
    alone = actor.verified_service is True and actor.delegated is not True
    return principal, SERVICE if alone else UNKNOWN


def is_direct_service(actor: Any, claims: Mapping[str, Any], audience: Any) -> bool:
    """A service that acts for itself and whose token is for arbora alone."""
    from arbora.security.actor_context import ActorType

    return (
        "act" not in claims
        and claims.get("aud") in (audience, [audience])
        and claims.get("delegation", []) in ([], ())
        and claims.get("principal_kind", "service") == "service"
        and actor.actor_type == ActorType.AUTOMATED_SERVICE
    )
