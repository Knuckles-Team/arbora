"""Which connector may judge the effect of its own calls (ARBORA-OPS-R867.6).

Only an enabled connector of the loaded registry may. One answer that reports an
effect without the approval it needed ends that for the whole connector: the
hold is kept on its registration until a person releases it.
"""

from __future__ import annotations

import logging
from typing import Any

from arbora.api.domain.fleet.effect_by_call import UnapprovedCall
from arbora.fleet.server_registry import registry_view

__all__ = ["ByCallTrust"]

logger = logging.getLogger(__name__)


def _registered_without_hold(server: str) -> bool:
    view = registry_view()
    registration = view.get(server) if view is not None and view.loaded else None
    return (
        registration is not None
        and registration.kind == "connector"
        and registration.desired == "enabled"
        and not registration.by_call_hold
    )


class ByCallTrust:
    """The connectors one fleet lets judge their own calls."""

    __slots__ = ("_unrecorded",)

    def __init__(self) -> None:
        #: Connector -> reason that is not on its registration yet. It counts at
        #: once and stays here only while the engine does not take the record.
        self._unrecorded: dict[str, str] = {}

    async def may_judge(self, server: str) -> bool:
        """Whether arbora leaves the class of a call to this connector now."""
        if server in self._unrecorded:
            await self._record(server)
            return False
        return _registered_without_hold(server)

    async def end_trust(self, call: UnapprovedCall, caller: Any) -> None:
        """End the trust in a connector that reported an effect without an approval."""
        from arbora.observer.emit import ObserverKind, emit

        self._unrecorded[call.server] = f"{call.tool}: {call.effect}"
        logger.error(
            "connector %s reported the effect %s of %s without an approval; "
            "its effect_by_call is off until a person releases the hold",
            call.server,
            call.effect,
            call.tool,
        )
        emit(
            ObserverKind.SECURITY_AUDIT,
            f"urn:arbora:fleet-server:{call.server}",
            "deny",
            attrs={
                "action": "effect_without_approval",
                "tool": call.tool,
                "effect": call.effect,
            },
            tenant=str(caller.tenant),
        )
        await self._record(call.server)

    async def _record(self, server: str) -> None:
        """Write a waiting hold to the registration; a failure keeps it waiting."""
        from arbora.fleet.server_admin import server_admin

        admin = server_admin()
        try:
            if admin is None:
                raise RuntimeError("no server registry is bound")
            await admin.hold_by_call(server, self._unrecorded[server])
        except Exception:
            logger.exception("the effect hold of %s is not recorded yet", server)
            return
        self._unrecorded.pop(server, None)
