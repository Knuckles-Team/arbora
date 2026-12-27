"""A person connects a chat account with their own account (ARBORA-MESSAGING-R007.3).

The code is made only for the person who asks for it on arbora's page. Whoever sends it in a
private chat links that chat account to the person. The person ends the link, or an
administrator does.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.registry import Effect, OpSpec, OwnThing, Verb
from arbora.core.call_secrets import current_secrets

__all__ = ["NATIVE_IDEMPOTENCY", "operations"]

#: The right of everybody over their own account.
_OWN = "identity:self"
_ADMIN = "identity:admin"


class LinkCode(Params):
    """A code that links one chat account, once and for a short time."""

    code: str
    ends_at_ms: int
    #: What the person writes in the private chat with arbora's bot.
    write: str


class LinksParams(Params):
    everybody: bool = Field(
        default=False, description="The links of all people; for administrators."
    )


class LinkedChat(Params):
    link_id: str
    #: ``telegram`` or another platform, and what it calls the account.
    platform: str
    account: str
    account_id: str
    linked_at_ms: int
    person: str


class LinkedChats(Params):
    links: list[LinkedChat] = Field(default_factory=list)


class LinkRemoveParams(Params):
    link_id: str = Field(min_length=1, max_length=64)


class LinkRemoved(Params):
    removed: bool


def _chats() -> Any:
    from arbora.messaging.host_ports import host_ports

    chats = host_ports().chats
    if chats is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "chats_not_composed"})
    if not chats.signed_in:
        raise OperationRefused("UNAVAILABLE", {"reason": "nobody_signs_in_here"})
    return chats


def _person(context: Any) -> str:
    """The person of the directory behind the call; a service has no chat account."""
    actor = getattr(context.caller.session, "actor", None)
    person = str(getattr(actor, "person_id", "") or "")
    if not person:
        raise OperationRefused("PRINCIPAL_NOT_ALLOWED")
    return person


def _administers(context: Any) -> bool:
    return _ADMIN in context.caller.effective_scopes


async def handle_code(
    context: Any, _params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    chats, person = _chats(), _person(context)
    with chats.as_process():
        code, ends_ms = await chats.links.new_code(str(context.caller.tenant), person)
    # Only its digest is kept, so no journal of the call may hold it either.
    current_secrets().learn([code])
    return {"code": code, "ends_at_ms": ends_ms, "write": f"/link {code}"}


async def handle_list(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    chats, person = _chats(), _person(context)
    if params["everybody"] and not _administers(context):
        raise OperationRefused("POLICY_DENIED", {"reason": "administrators_only"})
    with chats.as_process():
        held = await chats.links.held_by(str(context.caller.tenant))
    return {
        "links": [
            {
                "link_id": link.link_id,
                "platform": link.platform,
                "account": link.user_name,
                "account_id": link.user_id,
                "linked_at_ms": link.linked_at_ms,
                "person": link.principal,
            }
            for link in held
            if params["everybody"] or link.principal == person
        ]
    }


async def handle_remove(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    """End a link of the caller. What it started ends before its next step."""
    return await _ended(context, params["link_id"], _person(context))


async def handle_revoke(
    context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    """An administrator ends the link of anybody in the tenant."""
    return await _ended(context, params["link_id"], None)


async def _ended(context: Any, link_id: str, person: str | None) -> dict[str, Any]:
    """End the link of ``person``, or of anybody; an unseen one answers as an absent one."""
    chats, tenant = _chats(), str(context.caller.tenant)
    with chats.as_process():
        link = await chats.links.named(link_id)
        if link is None or not _may_end(link, tenant, person):
            raise OperationRefused("NOT_FOUND", {"field": "link_id"})
        return {"removed": await chats.links.end(link_id)}


def _may_end(link: Any, tenant: str, person: str | None) -> bool:
    return link.tenant == tenant and person in (None, link.principal)


#: A repeat finds the records that the first call left in the engine. A repeated request
#: for a code makes a new one and ends the old one.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "messaging.links.code": "medulla:KvCas",
        "messaging.links.remove": "medulla:KvCas",
        "messaging.links.revoke": "medulla:KvCas",
    }
)


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id="messaging.links.code",
            verb=Verb.MANAGE,
            summary="Get a code that connects your chat account, for example on Telegram",
            examples=("connect my telegram",),
            params=Params,
            result=LinkCode,
            handler="arbora.api.ops.chat_links.handle_code",
            scope=_OWN,
            only_a_person=True,
        ),
        build_read_op(
            op_id="messaging.links.list",
            summary="List the chat accounts that are connected to you",
            examples=("which chats are connected to my account",),
            params=LinksParams,
            result=LinkedChats,
            handler="arbora.api.ops.chat_links.handle_list",
            scope=_OWN,
        ),
        build_write_op(
            op_id="messaging.links.remove",
            verb=Verb.MANAGE,
            summary="Disconnect your chat account; what it started ends as well",
            examples=("disconnect my telegram",),
            params=LinkRemoveParams,
            result=LinkRemoved,
            handler="arbora.api.ops.chat_links.handle_remove",
            scope=_OWN,
            effect=Effect.DESTRUCTIVE,
            own_thing=OwnThing.CONFIRMED,
        ),
        build_write_op(
            op_id="messaging.links.revoke",
            verb=Verb.MANAGE,
            summary="Disconnect the chat account of somebody else, as an administrator",
            examples=("disconnect the telegram of a colleague who left",),
            params=LinkRemoveParams,
            result=LinkRemoved,
            handler="arbora.api.ops.chat_links.handle_revoke",
            scope=_ADMIN,
            effect=Effect.DESTRUCTIVE,
        ),
    )


specs = operations
