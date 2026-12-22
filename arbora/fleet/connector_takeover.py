"""The taken-over state of a connector that has no release record (ARBORA-FLEET-R101.19).

A connector built before release records exist cannot prove its release. The first
start after an upgrade takes such a connector over when the manifest names it and the
engine already held its pack. It is then served like an external server that a person
approved, at its manifest address only, until it is replaced or its time is up.

This module holds the state only: it reads no engine and opens no connection to a
server.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from arbora.api.domain.fleet.admission_models import canonical_digest
from arbora.core.action_names import is_destructive_action, is_read_name
from arbora.fleet.pinned_connection import AddressRefused, checked_address

__all__ = [
    "TAKEOVER_SECONDS",
    "WARNING_SECONDS",
    "Takeover",
    "in_private_network",
    "is_taken_over",
    "reads_only",
    "takeover_endpoint",
    "takeover_state",
]

#: How long a taken-over connector is served, and how long one prolongation adds.
TAKEOVER_SECONDS = 14 * 86_400.0
#: The time before the end in which arbora warns.
WARNING_SECONDS = 7 * 86_400.0
#: How long one address lookup is kept.
_LOOKUP_SECONDS = 30.0

State = Literal["none", "active", "expired", "ended"]


class Takeover(BaseModel):
    """What the first start after an upgrade recorded for one connector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: The digest of the endpoint and the package it is bound to.
    endpoint: str
    #: Seconds since the epoch at which it stops.
    until: float
    #: The server identity of its first connection; another one ends it.
    served: str = ""
    prolonged: bool = False
    #: Why it ended for good, or empty.
    ended: str = ""


def takeover_endpoint(registration: Any) -> str:
    """The digest of what a takeover is bound to: address, command, auth and package."""
    return canonical_digest(
        [repr(registration.endpoint_fields()), registration.package]
    )


def takeover_state(registration: Any, now: float | None = None) -> State:
    """Whether ``registration`` is served as a taken-over connector now."""
    takeover = getattr(registration, "takeover", None)
    if takeover is None:
        return "none"
    bound = takeover.endpoint == takeover_endpoint(registration)
    if registration.proven or takeover.ended or not bound:
        return "ended"
    current = time.time() if now is None else now
    return "active" if current < takeover.until else "expired"


def is_taken_over(registration: Any, now: float | None = None) -> bool:
    return takeover_state(registration, now) == "active"


def _tool_verb(server: str, tool: str) -> str:
    """The tool name without the leading words that only repeat the server's name."""
    own = set(re.split(r"[-_.]+", server.casefold()))
    words = [word for word in tool.casefold().split("_") if word]
    while len(words) > 1 and words[0] in own:
        words = words[1:]
    return "_".join(words)


def reads_only(server: str, tool: str, annotations: Mapping[str, Any] | None) -> bool:
    """Whether a tool says it reads and arbora's own name check also sees a read.

    One of the two alone is not enough: the statement of an unproven server is a
    claim, and a name can mislead.
    """
    if not annotations or annotations.get("readOnlyHint") is not True:
        return False
    verb = _tool_verb(server, tool)
    return is_read_name(verb) and not is_destructive_action(verb)


_lookups: dict[str, tuple[float, bool]] = {}


def _allowed_host(host: str) -> bool:
    try:
        checked_address(host)
    except AddressRefused:
        return False
    return True


def in_private_network(url: str) -> bool:
    """Whether every address of the server at ``url`` is in an allowed private network.

    A kept answer only decides the class; each request is checked again.
    """
    host = urlsplit(url).hostname
    if not host:
        return False
    now = time.monotonic()
    kept = _lookups.get(host)
    if kept is None or now - kept[0] > _LOOKUP_SECONDS:
        kept = _lookups[host] = (now, _allowed_host(host))
    return kept[1]
