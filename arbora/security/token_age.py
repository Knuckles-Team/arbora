"""From when on a person's tokens count (ARBORA-IDENTITY-R055).

A provider's access token stays valid until it ends, also after its person signed out or
lost a right. Arbora therefore keeps one record for each person: tokens issued before its
times open nothing, or change no roles. It is read at each request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["ALWAYS", "Cutoff"]

#: How far the provider's clock may be off, as for every other time in a token.
_SKEW = 30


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
        if self.everywhere and _signed_in(claims) <= self.everywhere + _SKEW:
            return True
        if not (self.tokens or self.signed_out):
            return False
        return issued <= self.signed_out or issued < self.tokens - _SKEW

    def lets_set_roles(self, claims: Mapping[str, Any]) -> bool:
        """Whether the token is surely from after the last loss of a right."""
        return not self.roles or _issued(claims) > self.roles + _SKEW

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


def _signed_in(claims: Mapping[str, Any]) -> int:
    """When the person signed in; the issue time where the provider does not say it."""
    signed_in, issued = claims.get("auth_time"), _issued(claims)
    return min(signed_in, issued) if type(signed_in) is int else issued


#: Of a person who never signed out and never lost a right.
ALWAYS = Cutoff()
