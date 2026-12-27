"""The mode in which arbora approves in a person's place (ARBORA-OPS-R918.29.1, .29.2).

The host allows the mode to named people. A person switches it on for themselves, and only
at arbora's own page after a new sign-in. Everybody who has it can see it and end it from
any client, and a run can end it as well, because that only makes arbora stricter.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.access.approval_decision import ApprovalRefusal
from arbora.access.bypass import MAX_MS
from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_switch import EVERY_SESSION
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, bound_service, build_read_op, build_write_op
from arbora.api.registry import Confirm, Effect, FreeInRun, OpSpec, Verb

__all__ = ["COVERS", "NATIVE_IDEMPOTENCY", "PAGE", "STAYS", "WARNING", "operations"]

_MINUTE_MS = 60_000
#: The right of everybody over their own account: whoever has the mode on can end it.
_OWN = "identity:self"
#: The page of arbora where a person switches the mode on.
PAGE = "/console/bypass"
#: What the person reads before switching it on; every front end shows the same words.
WARNING = (
    "A command can do everything your account can, also read passwords, send data and "
    "extend this mode."
)
COVERS = (
    "Changes, deletions and releases that you or your agents ask for, over the clients "
    "that the host names",
    "Files and commands in the folder that you work in",
    "Reads at outside systems, and addresses that an agent chose",
)
STAYS = (
    "Payments and orders",
    "Rights, people, passwords and the settings of arbora",
    "What two people decide",
    "A tool that does whatever its arguments say, and a call whose end is unknown",
    "An address that an agent chose, after it read a file with secrets",
    "Every website: no foreign site is covered",
)


class BypassOnParams(Params):
    session: str = Field(
        default=EVERY_SESSION,
        max_length=256,
        description="One conversation or coding session of yours; empty means all.",
    )
    minutes: int = Field(
        default=480,
        ge=1,
        le=MAX_MS // _MINUTE_MS,
        description="How long it is good for; the host can allow less.",
    )


class BypassOffParams(Params):
    session: str = Field(
        default=EVERY_SESSION,
        max_length=256,
        description="The session in which it ends; empty means everywhere.",
    )


class SwitchedOn(Params):
    """One switch that is on; an empty session means every session."""

    session: str
    since_ms: int
    until_ms: int


class BypassState(Params):
    """What the caller can see of the mode; of others only that somebody has it on."""

    #: Whether the mode is on for the caller, in any session.
    on: bool
    #: Whether the host lets the caller switch it on.
    allowed: bool = False
    switches: list[SwitchedOn] = Field(default_factory=list)
    #: The longest time of one switching on, and the end of the permission of the host.
    longest_minutes: int | None = None
    allowed_until_ms: int | None = None
    clients: list[str] = Field(default_factory=list)
    on_for_somebody: bool = False
    page: str = PAGE
    covers: list[str] = Field(default_factory=lambda: list(COVERS))
    stays: list[str] = Field(default_factory=lambda: list(STAYS))
    warning: str = WARNING


def _check_of(context: Any) -> BypassApprovals:
    approvals = getattr(context.operation_services, "approvals", None)
    check = getattr(approvals, "bypass", None)
    if check is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "bypass_not_composed"})
    found: BypassApprovals = check
    return found


async def _person(context: Any, check: BypassApprovals) -> str | None:
    """The person of the directory behind the call; also behind a run of theirs."""
    try:
        return await check.person_of(context.caller.session)
    except ApprovalRefusal:
        return None


async def _state(
    check: BypassApprovals, tenant: str, person: str | None
) -> dict[str, Any]:
    """The whole answer, also with what every client shows beside the state."""
    said = await _facts(check, tenant, person)
    return BypassState.model_validate(said).model_dump(mode="json")


async def _facts(
    check: BypassApprovals, tenant: str, person: str | None
) -> dict[str, Any]:
    host = check.switch.allowance(tenant)
    if host is None:
        return {"on": False}
    somebody = [
        bool(await check.switch.standing(tenant, one)) for one in sorted(host.people)
    ]
    if person not in host.people:
        return {"on": False, "on_for_somebody": any(somebody)}
    switches = [
        {"session": one.session, "since_ms": one.since_ms, "until_ms": one.until_ms}
        for one in await check.switch.standing(tenant, str(person))
    ]
    return {
        "on": bool(switches),
        "allowed": True,
        "switches": switches,
        "longest_minutes": host.longest_ms // _MINUTE_MS,
        "allowed_until_ms": host.until_ms,
        "clients": list(host.clients),
        "on_for_somebody": any(somebody),
    }


async def handle_bypass_get(
    context: Any, _params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    check, tenant = _check_of(context), str(context.caller.tenant)
    return await _state(check, tenant, await _person(context, check))


async def handle_bypass_on(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    """Switch the mode on for the person who confirmed this at the page."""
    check, tenant = _check_of(context), str(context.caller.tenant)
    person = await _person(context, check)
    allowed = check.switch.allowed(tenant, person) if person else None
    if person is None or allowed is None:
        raise OperationRefused("BYPASS_NOT_ALLOWED")
    session = str(params["session"])
    if session != EVERY_SESSION:
        await _require_own(context, session)
    lasts = int(params["minutes"]) * _MINUTE_MS
    if not await check.switch.on(allowed, person, session, lasts):
        raise OperationRefused("CONFLICT", {"reason": "bypass_changed_meanwhile"})
    return await _state(check, tenant, person)


async def _require_own(context: Any, session: str) -> None:
    """Refuse a session of somebody else like one that does not exist."""
    sessions = bound_service(context, "own_sessions", reason="sessions_not_composed")
    if not await sessions.has(context.caller.session, session):
        raise OperationRefused("NOT_FOUND", {"field": "session"})


async def handle_bypass_off(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    """End the mode of the caller; what is asked for next waits for a person again."""
    check, tenant = _check_of(context), str(context.caller.tenant)
    person = await _person(context, check)
    if person is not None and not await check.switch.off(
        tenant, person, str(params["session"])
    ):
        raise OperationRefused("CONFLICT", {"reason": "bypass_changed_meanwhile"})
    return await _state(check, tenant, person)


#: A repeat finds the state in the engine that the first one left there.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "approvals.bypass.on": "medulla:KvCas",
        "approvals.bypass.off": "medulla:KvCas",
    }
)


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="approvals.bypass.get",
            summary="Show whether arbora approves in your place, until when and for what",
            examples=("is the approval bypass on",),
            params=Params,
            result=BypassState,
            handler="arbora.api.ops.bypass.handle_bypass_get",
            scope=_OWN,
        ),
        build_write_op(
            op_id="approvals.bypass.on",
            summary="Let arbora approve in your place, for one session or for a time",
            examples=("switch the approval bypass on",),
            params=BypassOnParams,
            result=BypassState,
            handler="arbora.api.ops.bypass.handle_bypass_on",
            scope="approvals:decide",
            verb=Verb.MANAGE,
            effect=Effect.ADMIN,
            confirm=Confirm.CONSOLE,
            only_a_person=True,
        ),
        build_write_op(
            op_id="approvals.bypass.off",
            summary="End the approval bypass, in one session or everywhere",
            examples=("switch the approval bypass off",),
            params=BypassOffParams,
            result=BypassState,
            handler="arbora.api.ops.bypass.handle_bypass_off",
            scope=_OWN,
            free_in_run=FreeInRun.ALWAYS,
        ),
    )


specs = operations
