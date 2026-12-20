"""One governed ``fleet.call`` from inside a served handler (ARBORA-FLEET-R024.12).

Handlers that must reach a connector (a rollback, a scale, a chat post) go through the
same admission path as the served ``fleet.call`` operation: the gateway decides the
effect, then dispatches under the verified caller and the service identity of the
request. No handler keeps a client of its own.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.capability_binding import (
    Binding,
    CapabilityBinder,
    CapabilityUnavailable,
)


async def _rank(
    context: Any, capability: str, bindings: Sequence[Binding]
) -> list[str]:
    """The engine's order of one capability's providers; the floor decides nothing."""
    from arbora.api.domain.fleet.ranking import FLOOR_ONLY, RankCandidate

    ranking = context.services.get("fleet_ranking") or FLOOR_ONLY
    candidates = [RankCandidate(b.id, b.tool, capability, "tool") for b in bindings]
    ranked = await ranking.aordered("catalog.operation_rank", capability, candidates)
    # Only the engine's own answer reorders; otherwise the declared priority stands.
    return list(ranked.order) if ranked.source == "medulla" else []


async def capability_providers(
    context: Any, capability: str, *, exclude: Sequence[str] = ()
) -> list[Binding]:
    """The admitted providers of ``capability`` for this request, best first.

    ARBORA-FLEET-R121. None is the typed ``CAPABILITY_UNAVAILABLE`` refusal that
    names the capability and the declaration a connector must add.
    """

    async def rank(name: str, bindings: Sequence[Binding]) -> list[str]:
        return await _rank(context, name, bindings)

    try:
        return await CapabilityBinder(
            context.services.get("fleet_declarations")
        ).ordered(capability, rank, exclude=exclude)
    except CapabilityUnavailable as unavailable:
        raise OperationRefused(unavailable.code, unavailable.details) from None


async def call_capability(
    context: Any,
    capability: str,
    arguments: Mapping[str, Any],
    *,
    exclude: Sequence[str] = (),
) -> tuple[Binding, Any]:
    """Dispatch the best provider of ``capability``; its binding comes back with the result."""
    binding = (await capability_providers(context, capability, exclude=exclude))[0]
    result = await call_fleet_tool(
        context, binding.server, binding.tool, binding.call_arguments(arguments)
    )
    return binding, result


async def call_fleet_tool(
    context: Any, server: str, tool: str, arguments: Mapping[str, Any]
) -> Any:
    """Dispatch one connector tool through the request's fleet gateway."""
    from arbora.api.ops import fleet

    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "fleet gateway is not bound"})
    call_op = next(op for op in fleet.operations() if op.id == "fleet.call")
    params = {"server": server, "tool": tool, "arguments": dict(arguments)}
    caller = context.caller
    decision = await gateway.effect(call_op, params, caller)
    return await gateway.call(
        caller,
        server,
        tool,
        dict(arguments),
        expected_effect=decision.effect,
        service_identity=context.service_identity,
        owner=context.owner,
        owner_ref=getattr(context, "owner_ref", None),
        fleet_decision=decision,
        registry_digest=context.registry_digest,
    )


def refused_result(result: Any) -> bool:
    """Whether a connector answered with an error instead of a result."""
    if isinstance(result, Mapping):
        return bool(result.get("error") or result.get("isError"))
    return isinstance(result, str) and result.startswith("Error:")
