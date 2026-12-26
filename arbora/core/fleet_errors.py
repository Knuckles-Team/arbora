"""Errors of the fleet catalog that more than one unit raises or reads."""

from __future__ import annotations


class ToolNotCallable(PermissionError):
    """No connected server offers the tool to this caller.

    A tool that does not exist and one that the caller may not call answer the same.
    """

    #: Names like the asked one that this caller sees, as ``server/tool``.
    nearest: tuple[str, ...] = ()


class FleetScopeRequired(PermissionError):
    """The caller lacks a right that the fleet needs; nothing was sent."""

    missing: tuple[str, ...] = ()


__all__ = ["FleetScopeRequired", "FleetServerNotFound", "ToolNotCallable"]


class FleetServerNotFound(LookupError):
    """A per-server catalog read for a server the snapshot holds nothing for.

    Carries the server's pack status so the caller answers ``NOT_FOUND``
    with it, never an empty catalog (ARBORA-FLEET-R040.3)."""

    def __init__(self, server: str, pack_status: str) -> None:
        super().__init__(server)
        self.server = server
        self.pack_status = pack_status
