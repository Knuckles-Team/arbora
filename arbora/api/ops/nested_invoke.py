"""One registered operation invoked from inside another served handler.

An operation that is a name for another (a command, a function, a thin alias)
runs the target through the same invoke pipeline as the caller's own request.
The target's scopes, effect gates and audit apply to the caller unchanged, so a
name never grants what the target would refuse (ARBORA-OPS-R908, R913).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from arbora.api.domain.fleet.fleet_tool_call import capability_providers
from arbora.api.errors import FleetRefusal
from arbora.api.invoke.inner_calls import NestedCall, approved_inner, nested_key
from arbora.api.invoke.pipeline import OperationRefused, invoke
from arbora.api.ops.engine_calls import unavailable, unavailable_until
from arbora.api.registry import Confirm, Effect, OpSpec, Surface
from arbora.core.capability_binding import Binding
from arbora.core.claims import claim_values, params_digest
from arbora.security.operation_result import OpError, OpResult

logger = logging.getLogger(__name__)

NOT_CONNECTED = "no connected server offers this tool"
_CONNECT_ONE = "connect a server that offers it, then ask again"


async def invoke_capability(
    context: Any,
    capability: str,
    arguments: Mapping[str, Any],
    invoke: Callable[..., Any] | None = None,
    *,
    require: Callable[[Binding], None] = lambda _binding: None,
) -> tuple[Binding, Any]:
    """Run ``fleet.call`` on the best provider of ``capability`` (ARBORA-FLEET-R121).

    The provider's declaration names the tool and maps the core argument names;
    a capability nobody provides is the typed ``CAPABILITY_UNAVAILABLE``. ``invoke``
    replaces the nested invocation, for a caller that binds its own. ``require``
    may refuse the provider before anything is sent to it.
    """
    binding, call = await capability_call(context, capability, arguments)
    require(binding)
    return binding, await (invoke or invoke_registered)(context, "fleet.call", call)


async def capability_call(
    context: Any, capability: str, arguments: Mapping[str, Any]
) -> tuple[Binding, dict[str, Any]]:
    """The provider of ``capability`` and the params of the ``fleet.call`` that reaches it.

    A plan names the provider that its approver read, so its handler keeps that one while
    it still provides the capability (ARBORA-OPS-R918.20).
    """
    providers = await capability_providers(context, capability)
    approved = getattr(context, "inner", None)
    named = (approved.call.server, approved.call.tool) if approved else None
    binding = next((b for b in providers if (b.server, b.tool) == named), providers[0])
    return binding, {
        "server": binding.server,
        "tool": binding.tool,
        "arguments": binding.call_arguments(arguments),
    }


def tool_payload(reply: Any) -> Any:
    """What the tool itself answered, out of the result of a ``fleet.call``.

    The call answers with the whole result of the tool. Its structured part counts, and
    without one its text, read as JSON when it is JSON. A tool that returns no object has
    its answer under ``result``. A result that is marked as an error comes back as
    ``{"error": ...}`` alone, so nobody takes it for data.
    """
    value = reply.get("value", reply) if isinstance(reply, Mapping) else reply
    payload = _said(value)
    if isinstance(payload, Mapping) and set(payload) == {"result"}:
        payload = payload["result"]
    payload = _read_json(payload) if isinstance(payload, str) else payload
    return {"error": _named_error(payload)} if _is_error(value) else payload


def _is_error(value: Any) -> bool:
    marks = ("isError", "is_error")
    return isinstance(value, Mapping) and any(value.get(mark) for mark in marks)


def _named_error(payload: Any) -> Any:
    return payload.get("error", payload) if isinstance(payload, Mapping) else payload


def _said(value: Any) -> Any:
    if not isinstance(value, Mapping) or "content" not in value:
        return value
    structured = value.get("structuredContent", value.get("structured_content"))
    parts = value["content"] or [{}]
    return structured if structured is not None else parts[0].get("text")


def _read_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


async def connector_answer(context: Any, call: Mapping[str, Any]) -> Any:
    """What one connector tool answered; a tool that nobody serves is ``UNAVAILABLE``."""
    try:
        reply = await invoke_registered(context, "fleet.call", call)
    except OperationRefused as refused:
        if refused.code != "UNKNOWN_TOOL":
            raise
        raise unavailable_until(NOT_CONNECTED, _CONNECT_ONE) from None
    value = reply.get("value", reply) if isinstance(reply, Mapping) else reply
    if isinstance(value, Mapping) and set(value) == {"error"}:
        # The fleet has no such server or tool: refuse, never fabricate an answer.
        raise unavailable_until(NOT_CONNECTED, _CONNECT_ONE)
    return value


def registered(context: Any, op_id: str) -> OpSpec | None:
    """The served operation of that id, or ``None`` when absent or not composed."""
    services = getattr(context, "operation_services", None)
    return None if services is None else services.registry.get(op_id)


async def invoke_registered(
    context: Any,
    op_id: str,
    arguments: Mapping[str, Any],
    *,
    only: Callable[[OpSpec], bool] | None = None,
    key_suffix: str | None = None,
) -> Any:
    """Run one registered operation as the caller; refuse what is not allowed.

    ``only`` limits the targets (a function mark, a read effect). A target that
    is absent or filtered out answers ``NOT_FOUND``, the same either way.
    ``key_suffix`` names one of several nested calls of the same target under
    one outer request, so each journals under its own idempotency key instead
    of replaying the first. A result the pipeline did not execute (a plan it
    issued, a step-up it requires) refuses with its code; it is never returned
    as the target's value.
    """
    outer = getattr(context, "idempotency_key", None)
    result = await _nested(
        context,
        op_id,
        arguments,
        nested_key(outer, op_id, key_suffix),
        # The pipeline compares the call with the approved one.
        NestedCall(approved_inner(context, key_suffix)),
        only,
    )
    if isinstance(result, OpError) or result.code != "OK":
        raise OperationRefused(result.code, dict(result.details))
    return result.value


async def _nested(
    context: Any,
    op_id: str,
    arguments: Mapping[str, Any],
    key: str | None,
    nested: NestedCall,
    only: Callable[[OpSpec], bool] | None = None,
) -> OpResult | OpError:
    """One whole pass through the invoke pipeline as the caller of ``context``."""
    services = getattr(context, "operation_services", None)
    if services is None:
        raise unavailable("the operation registry is not composed")
    target = services.registry.get(op_id)
    if target is None or (only is not None and not only(target)):
        raise OperationRefused("NOT_FOUND")
    return await invoke(
        op_id,
        # An operation's params are frozen, and the target validates plain values.
        claim_values(arguments),
        context.caller,
        Surface.HTTP,
        services=services,
        idempotency_key=key,
        nested=nested,
    )


class ConnectorCallFailed(RuntimeError):
    """The connector was asked and nobody knows how it ended."""

    def __init__(self, server: str, tool: str, outcome: str) -> None:
        self.outcome = outcome
        super().__init__(f"{server} {tool}: {outcome}")


#: What the pipeline answers when a call left and no certain answer came back.
_UNKNOWN_OUTCOMES = frozenset({"INDETERMINATE", "TIMEOUT", "INTERNAL"})


async def call_connector(
    context: Any,
    server: str,
    tool: str,
    arguments: Mapping[str, Any],
    *,
    read_only: bool,
) -> Any:
    """One connector tool, called by a handler the way a caller of ``fleet.call`` does it.

    This is the only way from an operation to a connector (ARBORA-OPS-R918.30): the rights,
    the confirmation, the rule of approval, the guard for money, the capacity and the audit
    record are those of ``fleet.call``. A tool that a person has to approve refuses with
    ``CONFIRMATION_REQUIRED``. ``read_only`` refuses each tool that is not a read before
    anything is sent.
    """
    params = {"server": server, "tool": tool, "arguments": claim_values(arguments)}
    reads = await _is_read(context, params)
    if read_only and not reads:
        raise OperationRefused(
            "CONFIRMATION_REQUIRED",
            {"reason": "only a tool that reads may be called here", "tool": tool},
        )
    # A repeated write is the same write; a repeated read has to be read again, because
    # the journal keeps no answer of a connector.
    suffix = uuid.uuid4().hex if reads else params_digest(params)
    return await _asked(context, params, suffix, NestedCall())


async def call_covered_connector(context: Any, call: Mapping[str, Any]) -> Any:
    """The one connector call that the plan of the running operation covers.

    The operation stands in ``inner_calls.INNER_CALLS``, so its approver read this call; the
    pipeline compares both and refuses another one (ARBORA-OPS-R918.20).
    """
    return await _asked(context, call, None, NestedCall(approved_inner(context, None)))


async def _asked(
    context: Any, params: Mapping[str, Any], suffix: str | None, nested: NestedCall
) -> Any:
    """What the connector answered to one ``fleet.call``; anything else is raised."""
    outer = getattr(context, "idempotency_key", None) or context.caller.request_id
    key = nested_key(outer, "fleet.call", suffix)
    result = await _nested(context, "fleet.call", params, key, nested)
    if isinstance(result, OpError) or result.code != "OK":
        raise _connector_refusal(result, params["server"], params["tool"])
    value = result.value
    return value["value"] if isinstance(value, Mapping) and "value" in value else value


async def _is_read(context: Any, params: Mapping[str, Any]) -> bool:
    """Whether the pipeline will judge this call a read that asks nobody."""
    services = getattr(context, "operation_services", None)
    if services is None or services.fleet_effect is None:
        raise unavailable("the operation registry is not composed")
    try:
        decision = await services.fleet_effect(
            services.registry.get("fleet.call"), params, context.caller
        )
    except Exception:
        # The pipeline judges the call again and answers with the closed refusal.
        logger.debug("the effect of a connector call is not known yet", exc_info=True)
        return False
    return decision.effect is Effect.READ and decision.confirm is Confirm.NONE


def _told_by_arbora(details: Mapping[str, Any]) -> dict[str, Any]:
    """Why arbora did not send the call, when that is what stopped it."""
    said = ("reason", "next_step", "retry_after_s")
    return {name: details[name] for name in said if name in details}


def _connector_refusal(result: Any, server: str, tool: str) -> Exception:
    """The refusal of the inner call as its handler sees it; an unknown end is a failure."""
    if result.code in _UNKNOWN_OUTCOMES:
        return ConnectorCallFailed(server, tool, result.code)
    if getattr(result, "source", "") == "fleet":
        detail = result.details.get("detail")
        told = _told_by_arbora(result.details)
        return FleetRefusal(result.code, server, tool, detail=detail, told=told)
    return OperationRefused(result.code, dict(result.details))
