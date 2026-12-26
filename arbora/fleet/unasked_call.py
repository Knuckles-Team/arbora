"""Calls that go past ``fleet.call``, where nobody can be asked (ARBORA-FLEET-R077.2).

The harness can hold a toolset or a client of one server. Such a call has no plan and no
place for a person's answer. It is judged as ``fleet.call`` judges it, and a call that
would ask there is refused by the name of its tool.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, NoReturn

from arbora.api.errors import FleetRefusal
from arbora.api.registry import Confirm
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.gateway_ops import annotation_effect
from arbora.fleet.listed_servers import always_ask, is_payment_server
from arbora.fleet.own_approval import (
    argument_names,
    claims_approval,
    declares_confirm,
    unknown_claim,
)
from arbora.fleet.release_proof import recorded_effects

__all__ = ["UnaskedCalls"]

_REASON = "this way has nobody to ask; call the tool with act(op='fleet.call') instead"


class UnaskedCalls:
    """What may be sent to one server without a question.

    ``declarations`` are the accepted packs of the served fleet. A setting that can not be
    read counts as the strictest one.
    """

    def __init__(self, server: str, config: Any, declarations: Any = None) -> None:
        self._server = server
        self._rules = AskedCalls(
            lambda name: always_ask(name, config),
            declarations,
            lambda name: is_payment_server(name, config),
        )

    def require(
        self, listed: Iterable[Any], tool: str, arguments: Any, *, own: str = ""
    ) -> None:
        """Refuse the call by name when ``fleet.call`` would ask a person for it.

        ``listed`` are the tools that the server names now; one that it does not name says
        nothing about itself, so it counts as destructive. ``own`` is the name that the
        server gave to the tool, where the client calls it by another one.
        """
        found = next((one for one in listed if one.name == tool), None)
        schema = getattr(found, "input_schema", None)
        if unknown_claim(arguments, argument_names(schema)):
            self._refuse(tool)
        confirming = declares_confirm(schema) or claims_approval(arguments)
        declared = annotation_effect(
            getattr(found, "annotations", None), confirming=confirming
        )
        if self._asks_a_person(own or tool, declared, arguments):
            self._refuse(tool)

    def _asks_a_person(self, tool: str, declared: Any, arguments: Any) -> bool:
        """By what the server says now, or by what the record of the connector keeps."""
        judged = (declared, self._of_its_pack(tool))
        return any(self._asks(tool, one, arguments) for one in judged)

    def _of_its_pack(self, tool: str) -> Any:
        """The effect that the record of the connector keeps; a read when it keeps none."""
        kept = recorded_effects().get(self._server, {}).get(tool, "read")
        return annotation_effect(None, override=kept)

    def _asks(self, tool: str, declared: Any, arguments: Any) -> bool:
        judged = self._rules.judged(self._server, tool, declared, arguments)
        return judged[1] is not Confirm.NONE

    def _refuse(self, tool: str) -> NoReturn:
        raise FleetRefusal("CONFIRMATION_REQUIRED", self._server, tool, detail=_REASON)
