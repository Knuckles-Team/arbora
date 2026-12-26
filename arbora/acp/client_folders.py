"""Who may work in a folder of their own machine (ARBORA-ACP-R001.11.2)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from arbora.core.environment import read_env
from arbora.security.anonymous import loopback

from .session_policy import AcpRefusal, AcpRefusalReason

__all__ = ["ClientFolderAccess", "peer_of"]

#: A request with one of these came through another server, so its address says nothing.
_FORWARDED = ("forwarded", "x-forwarded-for", "x-real-ip")


def _groups() -> frozenset[str]:
    """The groups of ``ACP_CLIENT_FOLDER_GROUPS``; none means that no group is asked."""
    raw = read_env("ACP_CLIENT_FOLDER_GROUPS")
    named = json.loads(raw) if raw else []
    if not isinstance(named, list) or not all(isinstance(x, str) and x for x in named):
        raise ValueError("ACP_CLIENT_FOLDER_GROUPS must be a list of group names")
    return frozenset(named)


def peer_of(request: Any) -> str:
    """The address of the caller, or nothing when it is not known for certain."""
    if request.client is None or any(name in request.headers for name in _FORWARDED):
        return ""
    return str(request.client.host)


@dataclass(frozen=True)
class ClientFolderAccess:
    """The present right of one caller; asked at each start, load and effect."""

    #: The verified session of the caller at this moment.
    session: Callable[[], Any]
    peer: str

    def require(self) -> None:
        """Refuse with the reason and the setting that caused it."""
        if not read_env("ACP_CLIENT_FOLDERS"):
            raise AcpRefusal(
                AcpRefusalReason.CLIENT_FOLDERS_OFF, setting="ACP_CLIENT_FOLDERS"
            )
        actor = self.session().actor
        if not actor.authenticated and not loopback(self.peer):
            raise AcpRefusal(AcpRefusalReason.LOOPBACK_ONLY)
        named = _groups()
        if named and named.isdisjoint(actor.groups):
            raise AcpRefusal(
                AcpRefusalReason.NOT_IN_GROUP, setting="ACP_CLIENT_FOLDER_GROUPS"
            )
