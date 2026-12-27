"""Why a call meets a connector that is not ready, in one state (ARBORA-FLEET-R101.56).

"It is being read, try again" is true for a moment only. When the engine holds another pack
for good, or the connector is away, nothing changes by a new try. So a call names the real
state: the pack was refused, it waits for an operator, or the connector does not answer.
Only the first state asks for the call again.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.server_registry import registry_view

__all__ = [
    "MASS_WITHDRAWAL_CODE",
    "Reading",
    "Stopped",
    "awaits_approval",
    "bind_work",
    "is_stopped",
    "not_known",
    "note_answer",
    "note_stopped",
    "note_through",
    "reading",
    "refuse_not_ready",
    "refuse_silent",
]

#: The engine code that holds a large pack shrink for operator approval.
MASS_WITHDRAWAL_CODE = "PACK_MASS_WITHDRAWAL"


class Reading(StrEnum):
    """What keeps arbora from knowing what a connector declares."""

    BEING_READ = "connector_is_being_read"
    WAITS = "connector_waits_for_review"
    REFUSED = "connector_pack_refused"
    SILENT = "connector_does_not_answer"


_TOLD: Mapping[Reading, Mapping[str, Any]] = MappingProxyType(
    {
        Reading.BEING_READ: {
            "next_step": "Nothing was sent. The connector is being read, "
            "try again in a moment.",
            "retry_after_s": 1,
        },
        Reading.WAITS: {
            "next_step": "Nothing was sent. The new pack of the connector takes much "
            "away, so it waits for an operator, who approves it or keeps the old release.",
        },
        Reading.REFUSED: {
            "next_step": "Nothing was sent. The pack of the connector was refused. "
            "An operator reads the reason in fleet.status. "
            "Arbora tries it again later.",
        },
        Reading.SILENT: {
            "next_step": "Nothing was sent. The connector gives no "
            "usable answer. An operator looks whether it runs and lets arbora in. "
            "Arbora asks it again later.",
        },
    }
)
_NOT_IN_A_CODE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class Stopped:
    """How the last import of the pack of a connector ended without the pack."""

    state: Reading
    cause: str = ""


def awaits_approval(fault: Exception) -> bool:
    """Whether an approval lifts everything that stopped the pack."""
    return set(getattr(fault, "violations", ())) == {MASS_WITHDRAWAL_CODE}


def _view() -> ConfiguredView | None:
    view = registry_view()
    return view if isinstance(view, ConfiguredView) else None


def _cause(fault: Exception) -> str:
    """The first code that the fault names, as a refusal shows it."""
    code = getattr(fault, "code", None) or type(fault).__name__
    named = next(iter(getattr(fault, "violations", ())), str(code))
    return _NOT_IN_A_CODE.sub("_", named.lower()).strip("_")[:64]


def _is_silence(fault: BaseException | None) -> bool:
    """Whether the connector itself did not answer; any other fault is about its pack."""
    from arbora.fleet.onboarding_steps import ServerNotAnswering

    return isinstance(fault, (ServerNotAnswering, ConnectionError, TimeoutError))


def note_stopped(connector: str, fault: Exception) -> None:
    """The import of the pack ended with ``fault``; it counts until one comes through."""
    view = _view()
    if view is None:
        return
    if _is_silence(fault):
        view.silent.add(connector)
        return
    state = {True: Reading.WAITS, False: Reading.REFUSED}[awaits_approval(fault)]
    view.stopped[connector] = Stopped(state, _cause(fault))


def note_through(connector: str) -> None:
    """The pack of the connector came through."""
    view = _view()
    if view is not None:
        view.stopped.pop(connector, None)


def note_answer(connector: str, info: Mapping[str, Any]) -> None:
    """Keep whether the last question to the connector got an answer."""
    view = _view()
    if view is None:
        return
    if info.get("error"):
        view.silent.add(connector)
    else:
        view.silent.discard(connector)


def bind_work(works_on: Callable[[str], bool]) -> None:
    """``works_on`` says whether arbora still has to finish a connector."""
    view = _view()
    if view is not None:
        view.works_on = works_on


def is_stopped(connector: str) -> bool:
    """Whether the last import of its pack ended without it."""
    view = _view()
    return view is not None and connector in view.stopped


def _is_silent(view: ConfiguredView, connector: str) -> bool:
    """Whether it did not answer and arbora is not asking it at this moment."""
    first = view.release_first
    away = connector in view.silent or (
        first is not None and first.is_silent(connector)
    )
    return away and not view.works_on(connector)


def reading(connector: str) -> Stopped:
    """The one state of a connector that arbora can not judge yet."""
    view = _view()
    if view is None:
        return Stopped(Reading.BEING_READ)
    if _is_silent(view, connector):
        return Stopped(Reading.SILENT)
    return view.stopped.get(connector, Stopped(Reading.BEING_READ))


def not_known() -> tuple[str, ...]:
    """The enabled connectors whose pack arbora does not have: being read, stopped, silent."""
    view = _view()
    if view is None or not view.loaded:
        return ()
    names = (item.name for item in view.snapshot() if _is_enabled_connector(item))
    return tuple(name for name in names if _lacks_pack(view, name))


def _is_enabled_connector(item: Any) -> bool:
    return item.wanted and item.kind == "connector"


def _lacks_pack(view: ConfiguredView, name: str) -> bool:
    return view.works_on(name) or name in view.stopped or _is_silent(view, name)


def refuse_silent(connector: str) -> None:
    """Refuse a call of a connector that does not answer; any other one goes on."""
    if reading(connector).state is Reading.SILENT:
        refuse_not_ready(connector)


def refuse_not_ready(connector: str) -> None:
    """Refuse a call of this connector and name why it is not ready."""
    from arbora.api.invoke.pipeline import OperationRefused

    found = reading(connector)
    cause = {"cause": found.cause} if found.cause else {}
    raise OperationRefused(
        "UNAVAILABLE",
        {
            "server": connector,
            "reason": found.state.value,
            **_TOLD[found.state],
            **cause,
        },
    )
