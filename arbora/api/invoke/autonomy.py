"""Block an action until approval when medulla requires confirmation (ARBORA-OPS-R867).

Before the effect of any non-read operation the invoke pipeline asks the engine ``Decide``
with the typed ``AutonomyRequest`` question for the operation id. ``allow`` continues;
``require_confirmation`` refuses ``CONFIRMATION_REQUIRED`` until an approved plan for the
action exists, even for an operation that declares no confirmation of its own. Arbora
treats the verdict as a minimum and never lowers an operation's own ``confirm``. An
unreadable verdict refuses ``UNAVAILABLE``: the gate fails closed and has no knob.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from importlib import import_module
from types import MappingProxyType
from typing import Any

from arbora.security.operation_result import OpError

#: ``(action class, tenant, irreversible) -> the engine verdict``: ``allow`` or
#: ``require_confirmation`` (the typed ``AutonomyReading`` wire values).
AskVerdict = Callable[[str, str, bool], Awaitable[str]]

ALLOW = "allow"
REQUIRE_CONFIRMATION = "require_confirmation"
QUESTION_KIND = "autonomy_verdict"


REASON_UNAVAILABLE = "autonomy_verdict_unavailable"
REASON_CONFIRMATION = "autonomy_require_confirmation"
#: The closed hint a confirmation refusal carries: preview the call, then confirm.
HINT_PREVIEW = "preview_with_require_plan"
CAUSE_UNCALIBRATED = "uncalibrated"
#: An operator wrote an approval rule for exactly this operation.
CAUSE_STORED_RULE = "stored_rule"


class Verdict(str):
    """An engine verdict that also names why, when the engine said so.

    It compares and hashes as its plain value, so a reader that returns a bare
    ``str`` stays valid.
    """

    cause: str | None = None

    def __new__(cls, value: str, cause: str | None = None) -> Verdict:
        self = super().__new__(cls, value)
        self.cause = cause
        return self


#: The closed causes a refusal may name beside the reason (ARBORA-OPS-R867.1), each with
#: what else it says. Arbora publishes the schema while it starts, so that one ends by itself.
_CAUSES: Mapping[str, Mapping[str, Any]] = MappingProxyType(
    {
        "task_plan_schema_unverified": {},
        "task_plan_schema_unpublished": {"retry_after_s": 1},
    }
)


def _unavailable_details(exc: BaseException) -> dict[str, Any]:
    """The typed reason, plus the closed cause when the failed read named one.

    The refusal is never bare: a caller learns that the verdict was unreadable and,
    when the task-plan schema is not in force, that this is why.
    """
    details: dict[str, Any] = {"reason": REASON_UNAVAILABLE}
    cause = str(getattr(exc, "details", {}).get("cause"))
    if cause in _CAUSES:
        details |= {"cause": cause, **_CAUSES[cause]}
    return details


def _needs_confirmation(verdict: str) -> OpError:
    """The refusal of a verdict that needs a plan: never bare, it says how to proceed."""
    details = {"reason": REASON_CONFIRMATION, "hint": HINT_PREVIEW}
    cause = getattr(verdict, "cause", None)
    if cause == CAUSE_UNCALIBRATED:
        details["cause"] = cause
    return OpError("CONFIRMATION_REQUIRED", details)


async def require_autonomy_clearance(
    ask: AskVerdict | None,
    *,
    op_id: str,
    tenant: str,
    is_read: bool,
    plan_approved: bool,
    irreversible: bool = False,
) -> OpError | None:
    """``None`` when the action may run now, otherwise the refusal."""
    if ask is None or is_read:
        return None
    try:
        verdict = await ask(op_id, tenant, irreversible)
    except Exception as exc:
        logging.getLogger(__name__).debug(
            "an unreadable verdict is never an allow", exc_info=True
        )
        return OpError("UNAVAILABLE", _unavailable_details(exc))
    if verdict == ALLOW:
        return None
    if verdict == REQUIRE_CONFIRMATION:
        return None if plan_approved else _needs_confirmation(verdict)
    return OpError("UNAVAILABLE", {"reason": REASON_UNAVAILABLE})


#: ``send(method, params, tenant)`` reaches the engine as the host service identity.
VerdictSend = Callable[[str, dict[str, Any], str], Awaitable[Any]]


def autonomy_request(
    tenant: str,
    feature_schema: Mapping[str, Any],
    *,
    op_id: str,
    irreversible: bool,
) -> dict[str, Any]:
    """The engine ``DecideRequest`` of one ``autonomy_verdict`` question.

    The action class is the one declared option. The body is the typed
    ``AutonomyRequest``; an irreversible action also carries the ``irreversible`` safety
    class, so the engine requires confirmation by either rule.
    """
    from medulla.decision_client import DeclaredOption, decide_request, declared, param

    models = import_module("medulla.generated.models")

    irreversibility = models.IrreversibilityClass
    body = models.AutonomyRequest(
        irreversibility=(
            irreversibility.IRREVERSIBLE if irreversible else irreversibility.REVERSIBLE
        )
    ).model_dump(mode="json")
    return decide_request(
        tenant,
        (
            f"autonomy:{op_id}",
            QUESTION_KIND,
            "irreversible" if irreversible else "ordinary",
        ),
        declared([DeclaredOption(op_id)]),
        feature_schema,
        params=[param(QUESTION_KIND, QUESTION_KIND, body)],
    )


def verdict_of(record: Mapping[str, Any]) -> str:
    """The typed verdict of a sealed record.

    An abstention (every recorded outcome of the class is self-reported) earns no
    trust, so it reads as ``require_confirmation``. Any other shape raises.
    """
    models = import_module("medulla.generated.models")

    outcome = record.get("outcome")
    if isinstance(outcome, Mapping) and outcome.get("outcome") == "abstained":
        return REQUIRE_CONFIRMATION
    answer = models.FamilyAnswerAutonomy.model_validate(record["answer"]).value
    return str(getattr(answer.verdict, "value", answer.verdict))


def uncalibrated_cause(record: Mapping[str, Any]) -> str | None:
    """``uncalibrated`` when the engine has no clean outcome of the class to trust."""
    answer = record.get("answer")
    value = answer.get("value") if isinstance(answer, Mapping) else None
    clean = value.get("clean_outcomes") if isinstance(value, Mapping) else None
    return CAUSE_UNCALIBRATED if clean == 0 else None


def engine_verdict(
    send: VerdictSend,
    *,
    feature_schema: Callable[[str], Mapping[str, Any]],
    principal: Callable[[], str],
) -> AskVerdict:
    """The production ``AskVerdict`` over the engine ``Decide`` method.

    The host composes it from the same service-identity engine send the approval gate
    question uses (ARBORA-OPS-R867): one door, no second engine path. The record's
    receipt must name this request and the service principal.
    """
    from arbora.api.domain.deployment.placement import check_receipt, single_record

    async def ask(op_id: str, tenant: str, irreversible: bool) -> str:
        request = autonomy_request(
            tenant, feature_schema(tenant), op_id=op_id, irreversible=irreversible
        )
        # The wire params are ``MethodDecideParams``: the request under ``request``.
        record = single_record(await send("Decide", {"request": request}, tenant))
        check_receipt(record, request, principal())
        return Verdict(verdict_of(record), uncalibrated_cause(record))

    return ask


def served_autonomy(
    send: VerdictSend,
    *,
    feature_schema: Callable[[str], Mapping[str, Any]],
    principal: Callable[[], str],
) -> dict[str, AskVerdict]:
    """The ``InvokeServices`` change that composes the gate."""
    return {
        "autonomy": engine_verdict(
            send, feature_schema=feature_schema, principal=principal
        )
    }


def is_uncalibrated(refusal: OpError | None) -> bool:
    """Whether the engine only says that it has no experience with such an action yet."""
    if refusal is None or refusal.code != "CONFIRMATION_REQUIRED":
        return False
    return (refusal.details or {}).get("cause") == CAUSE_UNCALIBRATED


__all__ = [
    "ALLOW",
    "AskVerdict",
    "REQUIRE_CONFIRMATION",
    "autonomy_request",
    "engine_verdict",
    "require_autonomy_clearance",
    "served_autonomy",
    "verdict_of",
    "is_uncalibrated",
]
