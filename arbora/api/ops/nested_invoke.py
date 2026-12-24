"""One registered operation invoked from inside another served handler.

An operation that is a name for another (a command, a function, a thin alias)
runs the target through the same invoke pipeline as the caller's own request.
The target's scopes, effect gates and audit apply to the caller unchanged, so a
name never grants what the target would refuse (ARBORA-OPS-R908, R913).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.api.domain.fleet.fleet_tool_call import capability_providers
from arbora.api.invoke.inner_calls import NestedCall, approved_inner, nested_key
from arbora.api.invoke.pipeline import OperationRefused, invoke
from arbora.api.ops.engine_calls import unavailable
from arbora.api.registry import OpSpec, Surface
from arbora.core.capability_binding import Binding
from arbora.core.claims import claim_values
from arbora.security.operation_result import OpError

NOT_CONNECTED = "no connected server offers this tool"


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


async def connector_answer(context: Any, call: Mapping[str, Any]) -> Any:
    """What one connector tool answered; a tool that nobody serves is ``UNAVAILABLE``."""
    try:
        reply = await invoke_registered(context, "fleet.call", call)
    except OperationRefused as refused:
        if refused.code != "UNKNOWN_TOOL":
            raise
        raise unavailable(NOT_CONNECTED) from None
    value = reply.get("value", reply) if isinstance(reply, Mapping) else reply
    if isinstance(value, Mapping) and set(value) == {"error"}:
        # The fleet has no such server or tool: refuse, never fabricate an answer.
        raise unavailable(NOT_CONNECTED)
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
    services = getattr(context, "operation_services", None)
    if services is None:
        raise unavailable("the operation registry is not composed")
    target = services.registry.get(op_id)
    if target is None or (only is not None and not only(target)):
        raise OperationRefused("NOT_FOUND")
    outer = getattr(context, "idempotency_key", None)
    result = await invoke(
        op_id,
        # An operation's params are frozen, and the target validates plain values.
        claim_values(arguments),
        context.caller,
        Surface.HTTP,
        services=services,
        idempotency_key=nested_key(outer, op_id, key_suffix),
        # The pipeline compares the call with the approved one.
        nested=NestedCall(approved_inner(context, key_suffix)),
    )
    if isinstance(result, OpError) or result.code != "OK":
        raise OperationRefused(result.code, dict(result.details))
    return result.value
