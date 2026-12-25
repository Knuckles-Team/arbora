"""Whether a connector may be used now, from one table (ARBORA-FLEET-R101.47).

The administrator's switch, the release proof, the pack in the engine and the settings each
say something about a connector, and different parts of arbora learn of them. Each part
gives what it knows as :class:`Facts`. ``admission`` alone decides which one counts, so that
every part gives the same answer, and the answer names the state and the way out.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields
from enum import StrEnum
from typing import Any, Final

__all__ = ["ADMISSION_ORDER", "Admission", "Facts", "Verdict", "admission"]


class Admission(StrEnum):
    """What a connector is for whoever wants to use it."""

    UNREADABLE = "record_unreadable"
    REMOVED = "removed"
    WITHDRAWN = "pack_withdrawn"
    PART_WITHDRAWN = "part_withdrawn"
    DAMAGED = "record_damaged"
    SWITCHED_OFF = "switched_off"
    RELEASE_REFUSED = "release_refused"
    SETTINGS_MISSING = "settings_missing"
    ADDRESS_REFUSED = "address_refused"
    KEY_REFUSED = "listener_key_refused"
    ADMITTED = "admitted"


@dataclass(frozen=True, slots=True)
class Facts:
    """What one part of arbora knows against a connector; empty when it knows nothing."""

    unreadable: bool = False
    removed: bool = False
    pack_withdrawn: bool = False
    part_withdrawn: bool = False
    damaged: bool = False
    switched_off: bool = False
    #: Why the release does not fit.
    release: str = ""
    #: The settings that the deployment does not give the connector.
    missing: tuple[str, ...] = ()
    #: Why arbora may not reach the address of the connector.
    address: str = ""
    #: Why the listener key does not open the connector.
    listener_key: str = ""

    def __or__(self, other: Facts) -> Facts:
        """What both know together."""
        names = (item.name for item in fields(self))
        return Facts(**{n: getattr(self, n) or getattr(other, n) for n in names})


@dataclass(frozen=True, slots=True)
class Verdict:
    """The state of a connector, why it is so and what ends it."""

    state: Admission
    reason: str = ""
    next_step: str = ""
    #: The code of the failed check, for who may know the state.
    cause: str = ""

    @property
    def admitted(self) -> bool:
        return self.state is Admission.ADMITTED

    @property
    def why(self) -> str:
        """The reason in words with its code; empty for an admitted connector."""
        return f"{self.reason}: {self.cause}" if self.cause else self.reason

    def details(self) -> dict[str, Any]:
        """What a refusal says; the public answer shows these codes and sentences."""
        cause = {"cause": self.cause.lower()} if self.cause else {}
        return {"reason": self.reason, "next_step": self.next_step, **cause}


@dataclass(frozen=True, slots=True)
class _Rule:
    state: Admission
    holds: Callable[[Facts], object]
    reason: str
    next_step: str
    cause: Callable[[Facts], str] = lambda _facts: ""


_IMPORT = "An administrator imports the pack of the connector again."

#: The order in which a state counts: what somebody took away, then what an administrator
#: switched off, then what a check refused, then what is still to be set.
ADMISSION_ORDER: Final = (
    _Rule(
        Admission.UNREADABLE,
        lambda facts: facts.unreadable,
        "its registration in the engine can not be read",
        "An administrator registers the connector again.",
    ),
    _Rule(
        Admission.REMOVED,
        lambda facts: facts.removed,
        "an administrator has removed the connector",
        "An administrator brings it back with fleet.server.enable.",
    ),
    _Rule(
        Admission.WITHDRAWN,
        lambda facts: facts.pack_withdrawn,
        "the engine no longer holds the pack of the connector",
        _IMPORT,
    ),
    _Rule(
        Admission.PART_WITHDRAWN,
        lambda facts: facts.part_withdrawn,
        "the engine no longer holds it",
        "The present pack of the connector does not have it any more.",
    ),
    _Rule(
        Admission.DAMAGED,
        lambda facts: facts.damaged,
        "the record of the connector in the engine is damaged",
        _IMPORT,
    ),
    _Rule(
        Admission.SWITCHED_OFF,
        lambda facts: facts.switched_off,
        "an administrator has switched the connector off",
        "An administrator switches it on with fleet.server.enable.",
    ),
    _Rule(
        Admission.RELEASE_REFUSED,
        lambda facts: facts.release,
        "the release of the connector does not fit",
        "Install a release that fits, then an administrator uses fleet.server.enable.",
        lambda facts: facts.release,
    ),
    _Rule(
        Admission.SETTINGS_MISSING,
        lambda facts: facts.missing,
        "the connector lacks settings that its entry names",
        "An operator gives arbora these settings and starts it again.",
    ),
    _Rule(
        Admission.ADDRESS_REFUSED,
        lambda facts: facts.address,
        "arbora may not reach the address of the connector",
        "An operator names its host in MCP_HTTP_ALLOWED_PRIVATE_HOSTS or in "
        "allowed_private_hosts of its entry, or uses https for a public host.",
        lambda facts: facts.address,
    ),
    _Rule(
        Admission.KEY_REFUSED,
        lambda facts: facts.listener_key,
        "the listener key of the connector is missing or wrong",
        "An operator corrects the key in the setting that the entry of the connector "
        "names, then an administrator uses fleet.server.enable.",
        lambda facts: facts.listener_key,
    ),
)
_ADMITTED: Final = Verdict(Admission.ADMITTED)


def admission(facts: Facts) -> Verdict:
    """The one function that says what a connector is; the first rule that holds counts."""
    for rule in ADMISSION_ORDER:
        if rule.holds(facts):
            return Verdict(rule.state, rule.reason, rule.next_step, rule.cause(facts))
    return _ADMITTED
