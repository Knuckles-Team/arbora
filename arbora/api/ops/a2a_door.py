"""What the A2A door needs beside the runs: the card of a caller and the notifications.

Every A2A method is one operation (ARBORA-A2A-R042.2), so these are operations too and
answer the same over HTTP and MCP.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.domain.a2a.models import A2APushTarget, A2ASkill
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, bound_service
from arbora.api.ops.operator_surface import read_templates
from arbora.api.registry import AuditClass, Composite, Effect, OpSpec, Verb
from arbora.core.agent_names import OWN_WORK_SCOPE

READ_SCOPE = "kg:read"
#: The card is one answer, so it holds one page; the text of it names the rest.
MAX_CARD_AGENTS = 100
_MORE = (
    " This card does not hold all of them: find more with arbora.op/invoke and the "
    "operation roles.templates.list."
)


class CardParams(Params):
    """The card has no choice: it is about the caller."""


class PushSetParams(Params):
    task_id: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=2048)
    #: The caller's own token for their receiver (ARBORA-A2A-R013.6).
    token: str | None = Field(default=None, min_length=1, max_length=4096, repr=False)
    config_id: str = Field(default="", max_length=128, pattern=r"^[A-Za-z0-9._-]*$")


class PushListParams(Params):
    task_id: str = Field(min_length=1, max_length=80)


class PushRefParams(PushListParams):
    config_id: str = Field(default="", max_length=128)


class DoorResult(Params):
    value: dict[str, Any]


def _agent_skill(row: Mapping[str, Any]) -> A2ASkill:
    """One agent that the caller may start, and how a message names it."""
    name = str(row["template_id"])
    base = row.get("base")
    told = row.get("description") or (
        base.get("description") if isinstance(base, Mapping) else ""
    )
    return A2ASkill(
        id=name,
        name=str(row.get("name") or name)[:256],
        description=(
            f"{str(told or 'An agent of a connector.')[:1_000]} "
            f'Start it with "metadata": {{"agent_template": "{name}"}}.'
        ),
        tags=["agent", str(row["start"].get("connector") or "arbora")],
        input_modes=["text/plain"],
        output_modes=["text/plain"],
    )


def _startable(rows: Iterable[Mapping[str, Any]]) -> list[A2ASkill]:
    return [_agent_skill(row) for row in rows if row["start"]["startable"]]


async def _card(service: Any, context: Any, _params: Mapping[str, Any]) -> Any:
    """The public card, with the agents that this caller may start."""
    card = service.agent_card("/a2a")
    if "registry:read" not in context.caller.effective_scopes:
        return card.model_dump(mode="json", by_alias=True)
    page = await read_templates(context, limit=MAX_CARD_AGENTS)
    general = card.skills[0]
    if page.get("next_cursor"):
        general = general.model_copy(
            update={"description": general.description + _MORE}
        )
    skills = [general, *_startable(page["templates"])]
    return card.model_copy(update={"skills": skills}).model_dump(
        mode="json", by_alias=True
    )


def _wire(target: A2APushTarget) -> dict[str, Any]:
    return target.model_dump(mode="json", exclude_defaults=True)


async def _set(service: Any, _context: Any, params: Mapping[str, Any]) -> Any:
    text = params.get("token") or ""
    if not (text.isascii() and text.isprintable()) or " " in text:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"field": "token", "reason": "PUSH_TOKEN_INVALID"}
        )
    return _wire(
        await service.set_push_target(
            params["task_id"], params["url"], text, params.get("config_id") or ""
        )
    )


async def _list(service: Any, _context: Any, params: Mapping[str, Any]) -> Any:
    targets = await service.push_targets(params["task_id"])
    return {"items": [_wire(target) for target in targets]}


async def _get(service: Any, _context: Any, params: Mapping[str, Any]) -> Any:
    """The one target that the caller names, or the only one of the task."""
    wanted = params.get("config_id") or ""
    targets = await service.push_targets(params["task_id"])
    found = [target for target in targets if not wanted or target.config_id == wanted]
    if len(found) != 1:
        raise OperationRefused("NOT_FOUND")
    return _wire(found[0])


async def _delete(service: Any, _context: Any, params: Mapping[str, Any]) -> Any:
    await service.remove_push_target(params["task_id"], params["config_id"])
    return {"removed": params["config_id"]}


_Handler = Callable[[Any, Any, Mapping[str, Any]], Awaitable[Any]]
_HANDLERS: Mapping[str, _Handler] = MappingProxyType(
    {
        "a2a.card.get": _card,
        "agents.tasks.push.set": _set,
        "agents.tasks.push.get": _get,
        "agents.tasks.push.list": _list,
        "agents.tasks.push.stop": _delete,
    }
)


async def handle_door(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    from arbora.core.a2a_errors import A2ATaskIdInvalid
    from arbora.security.session import use_session

    service = bound_service(context, "a2a", reason="the A2A service is not composed")
    if context.caller.session is None:
        raise OperationRefused("UNAUTHENTICATED")
    with use_session(context.caller.session):
        try:
            return {"value": await _HANDLERS[op.id](service, context, params)}
        except (LookupError, A2ATaskIdInvalid):
            raise OperationRefused("NOT_FOUND") from None


def _op(op_id: str, summary: str, example: str, params: type[Params]) -> OpSpec:
    changes = op_id.endswith((".set", ".stop"))
    return OpSpec(
        id=op_id,
        verb=Verb.ACT if changes else Verb.ASK,
        summary=summary,
        examples=(example,),
        params=params,
        result=DoorResult,
        binding=Composite(handler="arbora.api.ops.a2a_door.handle_door"),
        scopes=frozenset({OWN_WORK_SCOPE if changes else READ_SCOPE}),
        effect=Effect.WRITE if changes else Effect.READ,
        audit=AuditClass.EVENT if changes else AuditClass.NONE,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _op(
            "a2a.card.get",
            "Get the A2A card with the agents you may start",
            "show the agent card for my account",
            CardParams,
        ),
        _op(
            "agents.tasks.push.set",
            "Send a notification to a web address when an owned agent task ends",
            "notify this address when the agent task ends",
            PushSetParams,
        ),
        _op(
            "agents.tasks.push.get",
            "Get one notification address of an owned agent task",
            "show where this agent task sends its notification",
            PushRefParams,
        ),
        _op(
            "agents.tasks.push.list",
            "List the notification addresses of an owned agent task",
            "list the notification addresses of this agent task",
            PushListParams,
        ),
        _op(
            "agents.tasks.push.stop",
            "Stop the notifications of an owned agent task to one address",
            "stop the notification of this agent task",
            PushRefParams,
        ),
    )


#: The worker writes one entry of the task under its id, so a repeated call changes nothing more.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "agents.tasks.push.set": "arbora.a2a.push:PushDeliveryWorker",
        "agents.tasks.push.stop": "arbora.a2a.push:PushDeliveryWorker",
    }
)

specs = operations
