"""Whether a connector call reads, changes something, or is asked about by itself.

One judgement for the question, the plan, the bypass and the count of changes in a program
(ARBORA-OPS-R867.24). It is made on the arguments that are sent. A change is only what an
own connector states as a write, with an empty list of what it can lead to. Everything
else that is no read is single, and says why.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from arbora.api.registry import Effect

__all__ = ["CallClass", "CallFacts", "CallKind", "class_of", "told_why"]


class CallKind(StrEnum):
    READ = "read"
    CHANGE = "change"
    #: The call has a question of its own, each time.
    SINGLE = "single"


@dataclass(frozen=True, slots=True)
class CallClass:
    kind: CallKind
    #: Why the call is single: names of ``_WHY`` or of consequences.
    why: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CallFacts:
    """What is known about one call, by its tool and by the arguments that are sent."""

    #: The declared effect, which the tool and the operator state.
    declared: Effect
    #: The call says that it reads, and nothing in its arguments contradicts that.
    reads: bool
    #: Arbora itself has reviewed that the call stops, cancels or only shows something.
    harmless: bool = False
    pays: bool = False
    #: Its arguments say what it does: a command, a query, a raw request.
    general: bool = False
    #: An argument chooses an act that destroys (ARBORA-OPS-R867.25).
    destroying_word: bool = False
    #: The server is one of our own connectors.
    own: bool = False
    #: Arbora holds the proof of the release and has read its pack.
    proven: bool = False
    #: The effect that the accepted pack states; empty when it says that nobody settled it,
    #: and ``None`` when the pack is from before that statement.
    stated: str | None = None
    #: What the accepted pack says that the call can lead to; ``None`` when it does not say.
    consequences: tuple[str, ...] | None = None


_WHY: Mapping[str, str] = MappingProxyType(
    {
        "money": "It can cost money.",
        "word": "Its arguments choose an act that destroys something.",
        "general": "What it does stands only in its arguments.",
        "destructive": "The connector says that it destroys something.",
        "foreign": "It belongs to a server that is not one of arbora's own connectors.",
        "unproven": "Arbora holds no proof of the release of this connector.",
        "old_pack": "The connector is from before it had to say what its tools do.",
        "unresolved": "The connector does not say what this does.",
        "unlisted": "The connector does not say what this can lead to.",
        "access": "It changes who has access.",
        "credentials": "It changes or shows credentials.",
        "delete": "It deletes something.",
        "mass_send": "It sends to a list of recipients.",
        "merge": "It merges a change.",
        "outsiders": "People outside of the organisation see it.",
        "publish": "It publishes something.",
        "release": "It releases something.",
        "settings": "It changes settings.",
    }
)


def told_why(why: str) -> str:
    """The reasons as sentences for the person who is asked; ``why`` is a plan's text."""
    return " ".join(_WHY[name] for name in why.split(",") if name in _WHY)


def class_of(facts: CallFacts) -> CallClass:
    """The class of a call; what nobody states is single."""
    if facts.reads and not facts.destroying_word:
        return CallClass(CallKind.READ)
    # A cancel that also buys pays, so the call itself still counts.
    by_the_pack = () if facts.harmless else _by_the_pack(facts)
    why = tuple(dict.fromkeys((*_by_the_call(facts), *by_the_pack)))
    return CallClass(CallKind.SINGLE if why else CallKind.CHANGE, why)


def _by_the_call(facts: CallFacts) -> list[str]:
    known = {
        "money": facts.pays,
        "word": facts.destroying_word,
        "general": facts.general,
        "destructive": facts.stated == Effect.DESTRUCTIVE.value,
    }
    return [name for name, holds in known.items() if holds]


def _by_the_pack(facts: CallFacts) -> tuple[str, ...]:
    """What the accepted pack leaves open or says; only the first thing that is missing."""
    missing = {
        "foreign": not facts.own,
        "unproven": not facts.proven,
        "old_pack": facts.stated is None,
        "unresolved": not facts.stated,
        # The tool states more now than its pack did.
        "destructive": facts.declared not in (Effect.READ, Effect.WRITE),
        "unlisted": facts.consequences is None,
    }
    first = next((name for name, holds in missing.items() if holds), "")
    return (first,) if first else facts.consequences or ()
