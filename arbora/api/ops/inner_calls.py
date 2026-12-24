"""The operations that another operation carries out, and the call each one makes.

A closed list (ARBORA-OPS-R918.20). An operation belongs here when its handler calls one
other operation and the target follows from its own definition. ``commands.execute`` stands
here because its target is known before it runs; the caller chooses it, so the approval of
the command never covers it; the same holds for ``development.delivery.effect``, whose
caller names server and tool. The target of a call that a program or a run chooses is not
known before, so that operation is not listed and each of its calls is judged on its own.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.inner_calls import InnerCall
from arbora.core.claims import claim_values

__all__ = ["INNER_CALLS", "inner_call_of"]

Derive = Callable[[Any, Mapping[str, Any]], Awaitable[InnerCall | None]]


async def _paper_order(context: Any, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.ops.finance import paper_order_call

    return InnerCall("fleet.call", await paper_order_call(context, params))


async def _order_change(context: Any, params: Mapping[str, Any]) -> InnerCall | None:
    from arbora.api.domain.finance.venue_capabilities import ORDERS_CANCEL
    from arbora.api.ops.nested_invoke import capability_call

    if params.get("action") != "cancel":
        return None
    arguments = {"order_id": params["order_id"]}
    _binding, call = await capability_call(context, ORDERS_CANCEL, arguments)
    return InnerCall("fleet.call", call)


async def _alias(op_id: str, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.ops.operator_surface import alias_call

    return InnerCall(*alias_call(op_id, params))


def _aliased(op_id: str) -> Derive:
    async def derive(_context: Any, params: Mapping[str, Any]) -> InnerCall:
        return await _alias(op_id, params)

    return derive


async def _workflow(_context: Any, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.ops.operator_surface import workflow_call

    return InnerCall("fleet.call", workflow_call("workflows.create", params))


async def _discover(context: Any, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.ops.atlas import discover_call

    return InnerCall("fleet.call", await discover_call(context, params))


async def _mapping(context: Any, params: Mapping[str, Any]) -> InnerCall | None:
    from arbora.api.ops.atlas import mapping_call

    if params.get("mapping") is not None:
        return None
    return InnerCall("fleet.call", await mapping_call(context, params))


async def _rollback(context: Any, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.domain.fleet.workload_calls import rollback_call
    from arbora.api.ops.nested_invoke import capability_call

    _binding, call = await capability_call(context, *rollback_call(params["service"]))
    return InnerCall("fleet.call", call)


async def _scale(context: Any, params: Mapping[str, Any]) -> InnerCall | None:
    from arbora.api.domain.fleet.scale_records import ScaleIntentRecord
    from arbora.api.domain.fleet.workload_calls import scale_call
    from arbora.api.ops.nested_invoke import capability_call

    if params.get("dry_run"):
        return None
    intent = ScaleIntentRecord.model_validate(claim_values(params["intent"]))
    try:
        capability, arguments = scale_call(intent)
    except (
        ValueError
    ):  # a runtime nobody scales: the actuator reports it, nothing is sent
        return None
    _binding, call = await capability_call(context, capability, arguments)
    return InnerCall("fleet.call", call)


async def _write_back(context: Any, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.ops.write_back import commit_call

    return InnerCall("fleet.call", commit_call(context, params))


async def _delivery_effect(_context: Any, params: Mapping[str, Any]) -> InnerCall:
    from arbora.api.ops.development_effects import effect_call

    return InnerCall("fleet.call", effect_call(params), covered=False)


async def _command(_context: Any, params: Mapping[str, Any]) -> InnerCall:
    return InnerCall(str(params["command"]), dict(params["args"]), covered=False)


INNER_CALLS: Mapping[str, Derive] = MappingProxyType(
    {
        "commands.execute": _command,
        "development.delivery.effect": _delivery_effect,
        "fleet.deploy_watch.dispatch": _rollback,
        "fleet.reconcile.run": _scale,
        "fleet.write_back.commit": _write_back,
        "ingest.sources.discover": _discover,
        "ingest.sources.mapping.propose": _mapping,
        "orders.change": _order_change,
        "orders.paper_submit": _paper_order,
        "resources.spawn": _aliased("resources.spawn"),
        "roles.instances.retire": _aliased("roles.instances.retire"),
        "workflows.create": _workflow,
    }
)


async def inner_call_of(
    context: Any, op_id: str, params: Mapping[str, Any]
) -> InnerCall | None:
    """The inner call of ``op_id`` with ``params``, or ``None`` when it makes none."""
    derive = INNER_CALLS.get(op_id)
    return None if derive is None else await derive(context, params)
