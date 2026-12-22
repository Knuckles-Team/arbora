"""Which connector calls a person approves one by one (ARBORA-OPS-R918.28).

A tool that destroys, administers or does not say what it does asks by its own effect. This
module adds the calls that ask although the tool declares less: a writing tool of an
external server, a money tool of an earlier connector release, a tool that changes
credentials or rights, and the servers that the operator lists.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.access.fixed_values import FixedValues
from arbora.access.rights_tools import changes_of
from arbora.access.shown_targets import TargetNotShown, target_values
from arbora.api.domain.finance.order_outlet import moves_money
from arbora.api.domain.finance.released_money_tools import asks_as_money
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet.listed_servers import require_direct
from arbora.fleet.server_class import call_needs_approval

__all__ = ["UNLISTED", "AskedCalls", "shown_target"]

_GRAVE = frozenset({Effect.DESTRUCTIVE, Effect.ADMIN})


class AskedCalls:
    """The effect that arbora judges a call by, and whether it has the built-in rule."""

    def __init__(self, level: Callable[[str], str], declarations: Any) -> None:
        self._level = level
        self._declarations = declarations

    def _listed_asks(self, server: str, effect: Effect) -> bool:
        level = self._level(server)
        return level == "all" or (level == "changes" and effect is not Effect.READ)

    def holds_secrets(self, server: str) -> bool:
        """Whether the operator lists ``server`` with ``all``."""
        return self._level(server) == "all"

    def require_direct(self, server: str, caller: Any) -> None:
        """Refuse a call that hands the answer of a server with secrets to anything else."""
        direct = caller is not None and caller.direct
        require_direct(server, self._level(server), direct=direct)

    def judged(
        self,
        server: str,
        tool: str,
        declared: tuple[Effect, Confirm, PrincipalRule],
        arguments: Any = None,
    ) -> tuple[Effect, Confirm, PrincipalRule]:
        """``declared``, or destructive with a plan when a person has to approve the call."""
        effect, _, principals = declared
        if effect in _GRAVE:
            return declared
        if self._listed_asks(server, effect) or _asks_by_itself(
            server, tool, arguments
        ):
            return Effect.DESTRUCTIVE, Confirm.PLAN, principals
        return declared

    def built_in(
        self, server: str, tool: str, effect: Effect, arguments: Any = None
    ) -> bool:
        """Whether a person can approve the call without a stored rule; never for money."""
        return effect in _GRAVE and not moves_money(
            self._declarations, server, tool, arguments
        )


def _asks_by_itself(server: str, tool: str, arguments: Any) -> bool:
    """A writing tool of an external server, or one that is known by its name."""
    return any(
        (
            changes_of(tool) is not None,
            asks_as_money(tool, arguments),
            call_needs_approval(server, tool),
        )
    )


def shown_target(tool: str, arguments: Any) -> FixedValues:
    """What the call acts on, for a tool whose name does not say it (R918.28)."""
    try:
        return target_values(tool, arguments)
    except TargetNotShown as missing:
        from arbora.api.invoke.pipeline import OperationRefused

        raise OperationRefused(
            "INVALID_ARGUMENT",
            {
                "field": f"arguments.{missing.argument}",
                "reason": "the person who approves has to read this value; "
                "give it as one line of at most 140 characters",
            },
        ) from None


#: No server is listed; the called tools ask by what they declare.
UNLISTED = AskedCalls(lambda _server: "", None)
