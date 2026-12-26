"""The methods of the A2A door, each one operation of arbora (ARBORA-A2A-R042.2).

The door itself reaches no service: a method that is not in ``METHODS`` does not exist, and
one that is in it goes through the checks, the limits and the audit of its operation.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from secrets import token_hex
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic.alias_generators import to_camel

from arbora.api.domain.a2a.models import (
    TRANSITION_PAGE_LIMIT,
    A2AMessage,
    A2AOperationInvokeParams,
    A2ATask,
)
from arbora.core.a2a_errors import A2AInvalid
from arbora.core.caller_line import RUN_OPERATION

from .push import TOKEN_REFERENCE

__all__ = ["CARD_OPERATION", "METHODS", "OP_INVOKE", "Call", "Method", "TaskEnded"]

OP_INVOKE = "arbora.op/invoke"
CARD_OPERATION = "a2a.card.get"


class TaskEnded(Exception):
    """The task had ended in another way before the cancel."""


class _Params(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="forbid"
    )


class _SendConfiguration(_Params):
    """The A2A ``MessageSendConfiguration`` fields arbora serves."""

    blocking: bool | None = None
    accepted_output_modes: list[str] | None = None
    history_length: int | None = Field(default=None, ge=0)


class _SendParams(_Params):
    message: A2AMessage
    configuration: _SendConfiguration | None = None
    context_budget_tokens: int | None = Field(default=None, ge=256, le=1_000_000)


class _TaskParams(_Params):
    id: str = Field(min_length=1, max_length=80)


class _GetParams(_TaskParams):
    #: Arbora stores no messages, so there is no history to cut.
    history_length: int | None = Field(default=None, ge=0)
    include_committed_event: bool = Field(default=False, strict=True)
    include_transition_history: bool = Field(default=False, strict=True)
    history_cursor: str | None = Field(default=None, min_length=1, max_length=512)
    history_limit: int = Field(
        default=TRANSITION_PAGE_LIMIT, ge=1, le=TRANSITION_PAGE_LIMIT
    )


class _ListParams(_Params):
    cursor: str | None = Field(default=None, max_length=1024)
    limit: int = Field(default=50, ge=1, le=100)


class _ResubscribeParams(_TaskParams):
    """``after_seq`` is the last ``event_seq`` the caller saw; 0 replays from the start."""

    after_seq: int = Field(default=0, ge=0, le=2**53)


class _PushConfig(_Params):
    url: str = Field(min_length=1, max_length=2048)
    id: str = Field(default="", max_length=128)
    #: The caller's own token for their receiver (ARBORA-A2A-R013.6).
    token: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    #: Only to refuse it by name: a caller names no secret of arbora.
    token_ref: Any = None


class _PushSetParams(_Params):
    task_id: str = Field(min_length=1, max_length=80)
    push_notification_config: _PushConfig


class _PushRefParams(_TaskParams):
    push_notification_config_id: str = Field(default="", max_length=128)


class _NoParams(_Params):
    """A method without parameters."""


@dataclass(frozen=True, slots=True)
class Call:
    """One call of the shared operation path."""

    op: str
    params: Mapping[str, Any]
    key: str | None = None
    #: The last event that the caller of a stream saw.
    after_seq: int = 0


@dataclass(frozen=True, slots=True)
class Method:
    """How one method becomes an operation, and its answer an answer of the protocol."""

    reads: type[BaseModel]
    call: Callable[[Any], Call]
    answer: Callable[[Any], Any]
    streams: bool = False


def message_key(message: A2AMessage) -> str:
    """The name of a send without its own key: the same message starts one run."""
    named = f"{message.context_id or ''}\n{message.message_id}".encode()
    return f"a2a-message:{hashlib.sha256(named).hexdigest()}"


def _own_key() -> str:
    """The name of one request that has no key.

    Clients of the protocol send none. A cancel and a push address end in the same state
    however often they are asked, so each request counts as one of its own.
    """
    return f"a2a-request:{token_hex(16)}"


def _run(sent: _SendParams, *, blocking: bool) -> Call:
    params: dict[str, Any] = {
        "message": sent.message.model_dump(mode="json", by_alias=True),
        "blocking": blocking,
    }
    if sent.context_budget_tokens is not None:
        params["context_budget_tokens"] = sent.context_budget_tokens
    return Call(RUN_OPERATION, params, message_key(sent.message))


def _send(sent: _SendParams) -> Call:
    """ARBORA-A2A-R001.6: ``blocking: false`` answers with the admitted task at once."""
    asked = sent.configuration
    return _run(sent, blocking=asked is None or asked.blocking is not False)


def _stream(sent: _SendParams) -> Call:
    return _run(sent, blocking=False)


def _get(asked: _GetParams) -> Call:
    params = asked.model_dump(exclude={"id", "history_length"}, exclude_none=True)
    return Call("agents.tasks.get", {"task_id": asked.id, "view": "protocol", **params})


def _list(asked: _ListParams) -> Call:
    params = asked.model_dump(exclude_none=True)
    return Call("agents.tasks.list", {**params, "view": "protocol"})


def _cancel(asked: _TaskParams) -> Call:
    return Call("agents.tasks.cancel", {"task_id": asked.id}, _own_key())


def _resubscribe(asked: _ResubscribeParams) -> Call:
    params = {"task_id": asked.id, "view": "protocol"}
    return Call("agents.tasks.get", params, after_seq=asked.after_seq)


def _push_set(asked: _PushSetParams) -> Call:
    config = asked.push_notification_config
    if "token_ref" in config.model_fields_set:
        raise A2AInvalid(TOKEN_REFERENCE, field="pushNotificationConfig.tokenRef")
    params: dict[str, Any] = {"task_id": asked.task_id, "url": config.url}
    if config.id:
        params["config_id"] = config.id
    if config.token is not None:
        params["token"] = config.token.get_secret_value()
    return Call("agents.tasks.push.set", params, _own_key())


def _push_ref(op: str) -> Callable[[_PushRefParams], Call]:
    def call(asked: _PushRefParams) -> Call:
        named = asked.push_notification_config_id
        return Call(op, {"task_id": asked.id, "config_id": named}, _own_key())

    return call


def _task(value: Any) -> dict[str, Any]:
    return A2ATask.model_validate(value).document()


def _canceled(value: Any) -> dict[str, Any]:
    """The task that stops; one that ended before in another way was not canceled."""
    task = _task(value)
    if task["status"]["state"] in {"completed", "failed", "rejected"}:
        raise TaskEnded
    return task


def _push(target: Mapping[str, Any]) -> dict[str, Any]:
    """A target in the words of the protocol; it says that a token is kept, never which."""
    shown = {"id": target["config_id"], "url": target["url"]}
    if target.get("has_token"):
        shown["hasToken"] = True
    if target.get("signature_key"):
        shown["signatureKey"] = target["signature_key"]
    return {"taskId": target["task_id"], "pushNotificationConfig": shown}


def _same(value: Any) -> Any:
    return value


#: The whole door. ``arbora.op/invoke`` names its operation itself.
METHODS: Mapping[str, Method] = MappingProxyType(
    {
        "message/send": Method(_SendParams, _send, _task),
        "message/stream": Method(_SendParams, _stream, _task, streams=True),
        "tasks/get": Method(_GetParams, _get, _same),
        "tasks/list": Method(_ListParams, _list, _same),
        "tasks/cancel": Method(_TaskParams, _cancel, _canceled),
        "tasks/resubscribe": Method(
            _ResubscribeParams, _resubscribe, _same, streams=True
        ),
        "tasks/pushNotificationConfig/set": Method(_PushSetParams, _push_set, _push),
        "tasks/pushNotificationConfig/get": Method(
            _PushRefParams, _push_ref("agents.tasks.push.get"), _push
        ),
        "tasks/pushNotificationConfig/list": Method(
            _TaskParams,
            lambda asked: Call("agents.tasks.push.list", {"task_id": asked.id}),
            lambda value: [_push(target) for target in value["items"]],
        ),
        "tasks/pushNotificationConfig/delete": Method(
            _PushRefParams, _push_ref("agents.tasks.push.stop"), lambda _value: None
        ),
        "agent/getAuthenticatedExtendedCard": Method(
            _NoParams, lambda _asked: Call(CARD_OPERATION, {}), _same
        ),
        OP_INVOKE: Method(
            A2AOperationInvokeParams,
            lambda asked: Call(asked.op, asked.params, asked.idempotency_key),
            _same,
        ),
    }
)
