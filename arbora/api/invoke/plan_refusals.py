"""What a person reads when a plan waits or is refused (ARBORA-HOST-R038.10)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.access.approval_decision import ApprovalRefusal
from arbora.access.approval_leases import APPROVAL_ID_PREFIX
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.open_calls import Earlier
from arbora.api.registry import OwnThing
from arbora.security.anonymous import how_to_decide
from arbora.security.operation_result import OpError


def approval_id_for(plan_ref: str) -> str:
    """The approval lease id of one gated plan: one item per plan."""
    return APPROVAL_ID_PREFIX + plan_ref.removeprefix("arbora_plan:")


class PersonStanding(StrEnum):
    """What a person's own confirmation may stand for."""

    #: On the console, with a fresh second factor.
    CONSOLE = "console"
    #: The one person of an installation without sign-in, on arbora's own page
    #: (ARBORA-IDENTITY-R004.6).
    LOCAL = "local"
    #: A program with the local secret, or one that the person started over stdio. It can
    #: be an agent, so it confirms only a write that no rule asks a person about.
    PROGRAM = "program"
    #: Signed in, in a program in which people write themselves. It answers what a run of theirs asked for in an
    #: ordinary write, and nothing else (ARBORA-OPS-R867.14).
    SESSION = "session"


@dataclass(frozen=True, slots=True)
class ConfirmingPerson:
    """The person who confirms their own plan on the console, and their own session."""

    roles: frozenset[str]
    mfa_at_ms: int
    #: Moves a control lease AS THIS PERSON, so the engine records them as the decider.
    transition: Callable[..., Awaitable[Any]]
    standing: PersonStanding
    #: When the provider proved a second factor in this session, or ``None``.
    second_factor_at_ms: int | None = None


_WHERE_TO_DECIDE = "approvals.decide, or the console approvals inbox"


#: The bypass covers the plan, and an earlier call of the same tool has no answer.
_LOOK_FIRST = (
    "An earlier call of this tool brought no certain answer. Look at the target first: "
    "the change may be there already."
)


#: The bypass covers the plan, and an earlier call of the same tool is not over.
EARLIER_CALL_RUNS = "earlier_call_runs"


_TRY_LATER = "An earlier call of this tool is still running. Try again later."


_BECAUSE_OF: Mapping[Earlier | None, Mapping[str, str]] = MappingProxyType(
    {
        Earlier.TO_CHECK: {"next_step": _LOOK_FIRST},
        Earlier.RUNNING: {"reason": EARLIER_CALL_RUNS, "next_step": _TRY_LATER},
    }
)


def _still_running(earlier: Earlier | None) -> OpError | None:
    """One call of a tool at a time under the bypass; a repeat asks nobody."""
    if earlier is not Earlier.RUNNING:
        return None
    return OpError("CAPACITY_THROTTLED", dict(_BECAUSE_OF[earlier]))


_FACTOR_FIRST: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        OwnThing.FRESH_FACTOR: {
            "next_step": "Sign in again with your second factor and send this plan "
            "again, or ask an operator to approve it."
        }
    }
)


def _wait_details(grant: Mapping[str, Any], plan_ref: str) -> dict[str, Any]:
    return {
        "reason": "approval_pending",
        "approver_roles": list(grant.get("approver_roles") or ()),
        "approval_id": approval_id_for(plan_ref),
        "where": _WHERE_TO_DECIDE,
        **_FACTOR_FIRST.get(grant.get("own_thing", ""), {}),
    }


def _with_approvers(
    refused: ApprovalRefusal, plan_ref: str, gate: GateResolution
) -> OpError:
    """The refusal of a plan, with who can approve it and where."""
    if refused.code not in {"APPROVAL_REQUIRED", "SELF_APPROVAL"}:
        return OpError(refused.code, refused.details())
    return OpError(
        "APPROVAL_REQUIRED",
        {
            **refused.details(),
            "approver_roles": list(gate.approver_roles),
            "approval_id": approval_id_for(plan_ref),
            "where": _WHERE_TO_DECIDE,
        },
    )


def _with_page(refused: OpError, person: ConfirmingPerson | None) -> OpError:
    """The refusal of a program's own confirmation, with the page that counts."""
    program = person is not None and person.standing is PersonStanding.PROGRAM
    details = refused.details or {}
    if not program or details.get("reason") != "approval_pending":
        return refused
    page = how_to_decide(str(details["approval_id"]))
    return OpError(refused.code, {**details, **page})
