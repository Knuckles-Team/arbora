"""From when on a person's tokens count (ARBORA-IDENTITY-R055).

A provider's access token stays valid until it ends, also after its person signed out or
lost a right. Arbora therefore keeps one record for each person: tokens issued before its
times open nothing, or change no roles. It is read at each request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["ALWAYS", "PROVIDER_SESSION_STAYS", "SKEW_S", "Cutoff", "signed_in_at"]

#: How far the provider's clock may be off in seconds, as for every time in a token.
SKEW_S = 30

#: What whoever ends all sessions has to know; arbora can not see it from its side.
PROVIDER_SESSION_STAYS = (
    "The person's session at the identity provider goes on. If the provider's tokens do "
    "not state the time of the sign-in (auth_time), a client that renews its token comes "
    "in again after 30 seconds. To keep the person out, end that session at the provider "
    "too, or disable the person."
)


@dataclass(frozen=True, slots=True)
class Cutoff:
    """The times of one person, in seconds."""

    #: Set at a sign-out, a lock-out and a lost right: older tokens are refused.
    tokens: int = 0
    #: Set when a right was taken away: older tokens never set roles again.
    roles: int = 0
    #: The issue time of the last token that signed out, by the provider's own clock.
    signed_out: int = 0
    #: Set when an administrator ended all sessions of the person; no right went with it.
    everywhere: int = 0

    def refuses(self, claims: Mapping[str, Any]) -> bool:
        """Whether the token is from before; a new sign-in within the skew is not.

        After the end of all sessions the skew counts the other way, and so does the time
        of the sign-in itself where the token states it: whoever renews tokens with a
        stolen sign-in always holds a young one.
        """
        issued = _issued(claims)
        if self.everywhere and signed_in_at(claims) <= self.everywhere + SKEW_S:
            return True
        if not (self.tokens or self.signed_out):
            return False
        return issued <= self.signed_out or issued < self.tokens - SKEW_S

    def ends_run(self, started: int) -> bool:
        """Whether work that began at ``started`` ends with all sessions of the person.

        No sign-in within the skew after that time counts, so no work begins in it either.
        """
        return bool(self.everywhere) and started <= self.everywhere + SKEW_S

    def lets_set_roles(self, claims: Mapping[str, Any]) -> bool:
        """Whether the token is surely from after the last loss of a right."""
        return not self.roles or _issued(claims) > self.roles + SKEW_S

    def with_later(self, other: Cutoff) -> Cutoff:
        """The later time of each kind; a time never moves back."""
        return Cutoff(
            tokens=max(self.tokens, other.tokens),
            roles=max(self.roles, other.roles),
            signed_out=max(self.signed_out, other.signed_out),
            everywhere=max(self.everywhere, other.everywhere),
        )


def _issued(claims: Mapping[str, Any]) -> int:
    issued = claims.get("iat")
    return issued if type(issued) is int else 0


def signed_in_at(claims: Mapping[str, Any]) -> int:
    """When the person signed in; the issue time where the provider does not say it."""
    signed_in, issued = claims.get("auth_time"), _issued(claims)
    return min(signed_in, issued) if type(signed_in) is int else issued


#: Of a person who never signed out and never lost a right.
ALWAYS = Cutoff()
