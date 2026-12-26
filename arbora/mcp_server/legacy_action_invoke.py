"""Serve a mapped legacy MCP action through the registry's one ``invoke`` pipeline.

``require_served_action`` decides what a retired action means; this module
makes a mapped action *run*. The verified caller comes from the MCP request's
session exactly as the MCP verbs derive it (``VerifiedMCPCaller`` through the
served projection), and the call goes to ``invoke`` with the mapped operation
id, so admission, policy, audit and refusal are the pipeline's own. No retired
handler is called (ARBORA-HOST-R005.2.9).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.errors import ArboraErrorCode, ArboraRefusal
from arbora.core.answer_json import answer_default
from arbora.mcp_server.host_caches import ToolTable
from arbora.mcp_server.legacy_action_mapping import (
    ResolvedAction,
    require_served_action,
)

#: Legacy argument names that the mapped operation names differently.
_ARGUMENT_FIELD: Mapping[tuple[str, str], str] = MappingProxyType(
    {("query.nl", "query"): "text"}
)


def _declared_fields(spec: Any) -> frozenset[str] | None:
    """The mapped operation's parameter names, or ``None`` for an engine schema."""
    return (
        frozenset(model_fields)
        if (model_fields := getattr(spec.params, "model_fields", None))
        else None
    )


def operation_params(
    resolved: ResolvedAction, arguments: Mapping[str, Any], spec: Any
) -> dict[str, Any]:
    """The mapped call's parameters: the entry's fixed ones plus the supplied arguments.

    An argument is forwarded when it is set and the operation declares it (an
    engine-schema operation validates its own names). The entry's fixed
    parameters always win.
    """
    declared = _declared_fields(spec)
    params: dict[str, Any] = {}
    for name, value in arguments.items():
        if value in ("", None, (), [], {}):
            continue
        field = _ARGUMENT_FIELD.get((resolved.operation or "", name), name)
        if declared is None or field in declared:
            params[field] = value
    params.update(resolved.params)
    return params


def _vault_sync_arguments(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """``secrets.sync`` params from the legacy ``vault_sync`` call: the service, and the JSON
    ``config_value`` holding ``env_keys`` and the optional ``values``. Never logged."""
    try:
        payload = json.loads(arguments.get("config_value") or "{}")
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise ArboraRefusal(
            code=ArboraErrorCode.INVALID_ARGUMENT,
            message="config_value must be a JSON object with env_keys and values",
            details={"action": "vault_sync"},
        )
    params = {
        "service": arguments.get("config_key"),
        "env_keys": payload.get("env_keys"),
    }
    if payload.get("values"):
        params["values"] = payload["values"]
    return {k: v for k, v in params.items() if v not in ("", None, [])}


def _operation_arguments(
    resolved: ResolvedAction, arguments: Mapping[str, Any], spec: Any
) -> dict[str, Any]:
    """The mapped call's parameters; ``vault_sync`` carries its keys and values in one JSON field."""
    if resolved.operation == "secrets.sync":
        return _vault_sync_arguments(arguments)
    return operation_params(resolved, arguments, spec)


def bound_params(
    resolved: ResolvedAction,
    arguments: Mapping[str, Any],
    spec: Any,
    declarations: Any,
) -> dict[str, Any]:
    """The mapped call's parameters, with a capability named by the mapping bound.

    A mapping that names a ``capability`` instead of a server gets the server and
    tool of the admitted provider, or the typed refusal (ARBORA-FLEET-R121).
    """
    params = _operation_arguments(resolved, arguments, spec)
    capability = params.pop("capability", None)
    if capability is not None:
        params.update(
            _provider_params(str(capability), declarations, resolved.action, arguments)
        )
    return params


#: The core argument a legacy argument carries for a capability the action names.
_CAPABILITY_ARGUMENTS: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {"secrets.set": MappingProxyType({"config_key": "key", "config_value": "value"})}
)


def _core_arguments(capability: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The legacy arguments set on the call, under the capability's core names."""
    return {
        core_name: arguments[legacy]
        for legacy, core_name in _CAPABILITY_ARGUMENTS.get(capability, {}).items()
        if arguments.get(legacy) not in ("", None)
    }


def _provider_params(
    capability: str, declarations: Any, action: str, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """The server, tool and arguments of the admitted provider of a capability (ARBORA-FLEET-R121).

    The arguments are the legacy ones renamed to the capability's core names, then
    to the provider's own parameters by its declaration. They are never logged.
    """
    from arbora.core.capability_binding import CapabilityBinder, CapabilityUnavailable

    try:
        binding = CapabilityBinder(declarations).bind(capability)
    except CapabilityUnavailable as unavailable:
        raise ArboraRefusal(
            code=ArboraErrorCode(unavailable.code),
            message=str(unavailable),
            details={**unavailable.details, "action": action},
        ) from None
    core = _core_arguments(capability, arguments)
    return {
        "server": binding.server,
        "tool": binding.tool,
        "arguments": binding.call_arguments(core),
    }


def _idempotency_key(spec: Any, caller: Any) -> str | None:
    """The request's own reference for a write that is not naturally idempotent.

    The retired tools carried no key; one MCP request is one effect, so its
    reference names it, and a replay of that request is the pipeline's replay.
    """
    from arbora.api.registry import Effect, Idempotency

    if spec.effect != Effect.WRITE or spec.idempotency == Idempotency.NATURAL:
        return None
    return str(getattr(caller, "request_id", "") or "") or None


def _mapped_operation(projection: Any, resolved: Any, action: str) -> tuple[str, Any]:
    """The registered operation a served action maps to, with its spec."""
    operation = resolved.operation
    spec = None if operation is None else projection.registry.get(operation)
    if spec is None or operation is None:
        raise ArboraRefusal(
            code=ArboraErrorCode.UNKNOWN_OP,
            message=f"Mapped operation {resolved.operation!r} is not registered",
            details={"action": action, "operation": resolved.operation},
        )
    return operation, spec


async def invoke_legacy_action(
    action: str,
    arguments: Mapping[str, Any],
    *,
    tools: ToolTable,
    tool: str | None = None,
) -> str:
    """Resolve ``action`` and run it through ``invoke`` as the verified caller.

    A retired action answers ``UNAVAILABLE`` and an unknown one
    ``INVALID_ARGUMENT`` (both raised by ``require_served_action``). A request
    with no verified caller answers ``UNAUTHENTICATED`` before any operation.
    The pipeline's envelope, success or refusal, is the text returned.
    """
    from arbora.api.invoke.steps import surface_caller_admitted
    from arbora.api.mcp.verbs import invoke_and_render

    resolved = require_served_action(action, tool)
    projection = tools.projection
    if projection is None:
        raise ArboraRefusal(
            code=ArboraErrorCode.UNAVAILABLE,
            message="The served operation projection is not composed",
            details={"action": action},
        )
    caller = projection.caller_for_request()
    if not surface_caller_admitted(caller):
        raise ArboraRefusal(
            code=ArboraErrorCode.UNAUTHENTICATED,
            message="A verified caller is required",
            details={"action": action},
        )
    operation, spec = _mapped_operation(projection, resolved, action)
    envelope = await invoke_and_render(
        projection,
        caller,
        operation,
        bound_params(resolved, arguments, spec, tools.declarations),
        plan_ref=None,
        idempotency_key=_idempotency_key(spec, caller),
        resolution=None,
    )
    return json.dumps(envelope, default=answer_default, sort_keys=True)
